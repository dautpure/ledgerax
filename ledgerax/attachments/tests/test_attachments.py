"""Attachments: uploads, file checks, access, retention lock and the screens."""

import datetime as dt
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import ProgrammingError, transaction
from django.urls import reverse
from django.utils import timezone

from ledgerax.attachments import folders, services
from ledgerax.attachments.models import Attachment, Folder, retention_end
from ledgerax.attachments.registry import TARGETS
from ledgerax.books.chart import ensure_chart
from ledgerax.books.models import LedgerAccount
from ledgerax.books.tax import default_tax_rate
from ledgerax.compliance.models import ComplianceTask
from ledgerax.core.models import AuditEvent
from ledgerax.core.rls import tenant_context
from ledgerax.payroll.models import Employee
from ledgerax.purchases.models import Bill, BillLine, Expense
from ledgerax.purchases.services import approve_bill
from ledgerax.tenancy.models import Membership

D = Decimal
PDF = b"%PDF-1.7\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def pdf(name="invoice.pdf", content=PDF):
    return SimpleUploadedFile(name, content, content_type="application/pdf")


def login(client, user, company):
    client.force_login(user)
    session = client.session
    session["active_company_id"] = company.pk
    session.save()
    return client


@pytest.fixture
def owner(client, books):
    """Alice (owner) with Acme Ops active."""
    return login(client, books["alice"], books["company"])


@pytest.fixture
def bill(books):
    company = books["company"]
    b = Bill.objects.create(
        account=company.account,
        company=company,
        contact=books["supplier"],
        supplier_reference="F-1",
        bill_date=dt.date(2026, 11, 4),
    )
    BillLine.objects.create(
        bill=b,
        description="Laptop stand",
        expense_account=LedgerAccount.objects.get(company=company, code="4300"),
        vat_code="P21",
        net_amount=D("100.00"),
    )
    return b


def test_every_target_points_at_a_real_model():
    from django.apps import apps

    for label in TARGETS:
        assert apps.get_model(label) is not None, label


def test_upload_view_open_and_audit(owner, bill):
    r = owner.post(
        reverse("attachments:upload", args=["purchases.bill", bill.pk]),
        {"files": [pdf(), SimpleUploadedFile("scan.png", PNG)], "note": "Original"},
    )
    assert r.status_code == 302 and r.url == reverse("purchases:bill_detail", args=[bill.pk])
    atts = list(services.for_record(bill))
    assert {a.name for a in atts} == {"invoice.pdf", "scan.png"}
    att = next(a for a in atts if a.name == "invoice.pdf")
    assert att.company_id == bill.company_id and att.account_id == bill.account_id
    assert att.mime_type == "application/pdf" and att.size == len(PDF) and att.note == "Original"
    assert att.retain_until == retention_end(timezone.localdate())
    key = str(att.file.name)
    assert key.startswith(f"attachments/{bill.account_id}/{bill.company_id}/")
    assert "invoice" not in key  # storage keys never reuse the user's name
    r = owner.get(reverse("attachments:download", args=[att.pk]))
    assert r.status_code == 200 and b"".join(r.streaming_content) == PDF
    assert r["Content-Type"] == "application/pdf" and "inline" in r["Content-Disposition"]
    assert r["X-Content-Type-Options"] == "nosniff"
    r = owner.get(reverse("attachments:download", args=[att.pk]) + "?download=1")
    assert "attachment" in r["Content-Disposition"]
    assert AuditEvent.objects.filter(action="attachment.add", object_id=str(att.pk)).exists()
    page = owner.get(reverse("purchases:bill_detail", args=[bill.pk])).content.decode()
    assert "Attachments" in page and "invoice.pdf" in page and "scan.png" in page


@pytest.mark.parametrize(
    ("name", "content", "message"),
    [
        ("virus.exe", b"MZ", "not accepted"),
        ("fake.pdf", b"MZ\x90\x00", "not a real PDF"),
        ("photo.jpg", PDF, "not a real JPG"),
        ("empty.pdf", b"", "empty"),
    ],
)
def test_bad_files_are_refused(bill, books, name, content, message):
    with pytest.raises(ValidationError, match=message):
        services.add(bill, [SimpleUploadedFile(name, content)], books["alice"])
    assert not Attachment.objects.exists()


def test_large_and_duplicate_files_are_refused(bill, books, monkeypatch):
    monkeypatch.setattr(services, "MAX_BYTES", 10)
    with pytest.raises(ValidationError, match="larger than"):
        services.add(bill, [pdf()], books["alice"])
    monkeypatch.undo()
    services.add(bill, [pdf()], books["alice"])
    with pytest.raises(ValidationError, match="already attached"):
        services.add(bill, [pdf("copy.pdf")], books["alice"])
    with pytest.raises(ValidationError, match="at most"):
        services.add(bill, [pdf(f"{i}.pdf", PDF + bytes([i])) for i in range(11)], books["alice"])
    assert services.for_record(bill).count() == 1


def test_wrong_record_type_is_refused(owner, books):
    with pytest.raises(ValueError, match="does not take attachments"):
        services.add(books["acme"], [pdf()], books["alice"])
    r = owner.post(reverse("attachments:upload", args=["users.user", books["alice"].pk]))
    assert r.status_code == 404


def test_attachments_are_isolated_between_tenants(client, books, bill):
    att = services.add(bill, [pdf()], books["alice"])[0]
    with tenant_context(books["beta"].pk):
        assert not Attachment.objects.exists()
    with tenant_context(books["acme"].pk):
        assert Attachment.objects.count() == 1
    login(client, books["carol"], books["beta_co"])
    assert client.get(reverse("attachments:download", args=[att.pk])).status_code == 404
    r = client.post(
        reverse("attachments:upload", args=["purchases.bill", bill.pk]), {"files": [pdf("x.pdf")]}
    )
    assert r.status_code == 404
    assert client.post(reverse("attachments:remove", args=[att.pk])).status_code == 404
    assert "invoice.pdf" not in client.get(reverse("attachments:archive")).content.decode()


def test_attachments_follow_the_active_company(client, books, bill):
    att = services.add(bill, [pdf()], books["alice"])[0]
    login(client, books["alice"], books["acme_hold"])
    assert client.get(reverse("attachments:download", args=[att.pk])).status_code == 404
    assert "invoice.pdf" not in client.get(reverse("attachments:archive")).content.decode()


def test_payroll_files_only_for_payroll_roles(client, books):
    ops = books["company"]
    emp = Employee.objects.create(
        account=ops.account,
        company=ops,
        number="001",
        name="Sam Staff",
        start_date=dt.date(2025, 6, 1),
        monthly_salary=D("3000.00"),
    )
    att = services.add(emp, [pdf("id-copy.pdf")], books["alice"])[0]
    login(client, books["bob"], ops)  # member: may not see salaries
    assert client.get(reverse("attachments:download", args=[att.pk])).status_code == 404
    assert "id-copy.pdf" not in client.get(reverse("attachments:archive")).content.decode()
    login(client, books["alice"], ops)
    assert client.get(reverse("attachments:download", args=[att.pk])).status_code == 200
    assert (
        "id-copy.pdf"
        in client.get(reverse("payroll:employee_documents", args=[emp.pk])).content.decode()
    )


def test_read_only_users_cannot_upload_or_remove(client, books, bill):
    att = services.add(bill, [pdf()], books["alice"])[0]
    Membership.objects.filter(company=books["company"], user=books["bob"]).update(
        role=Membership.Role.READ_ONLY
    )
    login(client, books["bob"], books["company"])
    url = reverse("attachments:upload", args=["purchases.bill", bill.pk])
    assert client.post(url, {"files": [pdf("b.pdf", PDF + b"b")]}).status_code == 403
    assert client.post(reverse("attachments:remove", args=[att.pk])).status_code == 403
    assert client.get(reverse("attachments:download", args=[att.pk])).status_code == 200
    page = client.get(reverse("purchases:bill_detail", args=[bill.pk])).content.decode()
    assert "invoice.pdf" in page and "Add files" not in page


def test_remove_rules_draft_grace_and_lock(owner, books, bill):
    draft_att = services.add(bill, [pdf()], books["alice"])[0]
    r = owner.post(
        reverse("attachments:remove", args=[draft_att.pk]),
        {"next": "https://evil.example/"},
    )
    assert r.url == reverse("purchases:bill_detail", args=[bill.pk])  # no open redirect
    draft_att.refresh_from_db()
    assert draft_att.is_removed and draft_att.removed_by == books["alice"]
    assert services.for_record(bill).count() == 0
    assert services.for_record(bill, include_removed=True).count() == 1

    approve_bill(bill)
    fresh = services.add(bill, [pdf("second.pdf", PDF + b"2")], books["alice"])[0]
    assert services.lock_reason(fresh, bill) == ""  # wrong file: removable for 24 hours
    later = timezone.now() + dt.timedelta(hours=25)
    assert "kept until" in services.lock_reason(fresh, bill, later)
    Attachment.objects.filter(pk=fresh.pk).update(uploaded_at=timezone.now() - dt.timedelta(days=2))
    fresh.refresh_from_db()
    owner.post(reverse("attachments:remove", args=[fresh.pk]))
    fresh.refresh_from_db()
    assert not fresh.is_removed
    rows = services.rows(bill, can_write=True)
    assert len(rows) == 1 and not rows[0].can_remove and "7-year" in rows[0].lock_reason


def test_database_refuses_deleting_or_swapping_proof(books, bill):
    att = services.add(bill, [pdf()], books["alice"])[0]
    with tenant_context(books["acme"].pk):
        with pytest.raises(ProgrammingError, match="cannot be deleted"), transaction.atomic():
            Attachment.objects.filter(pk=att.pk).delete()
        with pytest.raises(ProgrammingError, match="cannot be changed"), transaction.atomic():
            Attachment.objects.filter(pk=att.pk).update(sha256="0" * 64)
        with pytest.raises(ProgrammingError, match="cannot be changed"), transaction.atomic():
            Attachment.objects.filter(pk=att.pk).update(object_id=att.object_id + 1)
        Attachment.objects.filter(pk=att.pk).update(note="Signed copy")
    assert Attachment.objects.get(pk=att.pk).note == "Signed copy"


def test_rls_refuses_rows_for_another_tenant(books, bill):
    att = services.add(bill, [pdf()], books["alice"])[0]
    with (
        tenant_context(books["beta"].pk),
        pytest.raises(ProgrammingError, match="row-level security"),
        transaction.atomic(),
    ):
        Attachment.objects.create(
            account_id=books["acme"].pk,
            company=books["company"],
            content_type=att.content_type,
            object_id=bill.pk,
            file=att.file.name,
            name="planted.pdf",
            mime_type="application/pdf",
            size=1,
            sha256="0" * 64,
        )


def test_bill_form_attaches_the_supplier_invoice(owner, books):
    company = books["company"]
    acc = LedgerAccount.objects.get(company=company, code="4300")
    data = {
        "contact": books["supplier"].pk,
        "supplier_reference": "INV-9",
        "bill_date": "2026-11-05",
        "due_date": "",
        "notes": "",
        "lines-TOTAL_FORMS": "1",
        "lines-INITIAL_FORMS": "0",
        "lines-MIN_NUM_FORMS": "0",
        "lines-MAX_NUM_FORMS": "1000",
        "lines-0-description": "Chair",
        "lines-0-expense_account": acc.pk,
        "lines-0-tax_rate": default_tax_rate(company, "P21").pk,
        "lines-0-net_amount": "100.00",
        "approve": "1",
    }
    r = owner.post(reverse("purchases:bill_create"), {**data, "files": [pdf("bad.pdf", b"x")]})
    assert r.status_code == 200 and "not a real PDF" in r.content.decode()
    assert not Bill.objects.exists()
    r = owner.post(reverse("purchases:bill_create"), {**data, "files": [pdf()]})
    bill = Bill.objects.get()
    assert r.status_code == 302 and bill.status == Bill.Status.OPEN
    assert [a.name for a in services.for_record(bill)] == ["invoice.pdf"]


def test_expense_form_attaches_the_receipt(owner, books):
    company = books["company"]
    data = {
        "date": "2026-11-05",
        "merchant": "Coolblue",
        "description": "Mouse",
        "expense_account": LedgerAccount.objects.get(company=company, code="4300").pk,
        "tax_rate": default_tax_rate(company, "P21").pk,
        "gross_amount": "36.30",
        "paid_from": "bank",
    }
    r = owner.post(reverse("purchases:expense_create"), {**data, "files": [pdf("r.exe")]})
    assert r.status_code == 200 and not Expense.objects.exists()
    r = owner.post(
        reverse("purchases:expense_create"), {**data, "files": [SimpleUploadedFile("r.png", PNG)]}
    )
    assert r.status_code == 302
    assert services.for_record(Expense.objects.get()).get().mime_type == "image/png"


def test_archive_filters_and_compliance_task_page(owner, books, bill):
    ensure_chart(books["company"])
    company = books["company"]
    task = ComplianceTask.objects.create(
        account=company.account,
        company=company,
        kind=ComplianceTask.Kind.INSURANCE,
        title="Renew professional liability insurance",
        due_date=dt.date(2027, 1, 31),
    )
    services.add(bill, [pdf()], books["alice"])
    services.add(task, [pdf("policy.pdf", PDF + b"p")], books["alice"])
    services.add(books["supplier"], [pdf("contract.pdf", PDF + b"c")], books["alice"])
    services.add(company, [pdf("kvk.pdf", PDF + b"k")], books["alice"])
    page = owner.get(reverse("attachments:archive")).content.decode()
    for name in ("invoice.pdf", "policy.pdf", "contract.pdf", "kvk.pdf"):
        assert name in page
    page = owner.get(reverse("attachments:archive") + "?type=crm.contact:supplier").content.decode()
    assert "contract.pdf" in page and "invoice.pdf" not in page
    page = owner.get(reverse("attachments:archive") + "?q=polic").content.decode()
    assert "policy.pdf" in page and "kvk.pdf" not in page
    page = owner.get(reverse("compliance:task", args=[task.pk])).content.decode()
    assert "policy.pdf" in page and "Renew professional liability insurance" in page
    cal = owner.get(reverse("compliance:calendar") + "?show=all").content.decode()
    assert reverse("compliance:task", args=[task.pk]) in cal
    assert "kvk.pdf" in owner.get(reverse("web:company")).content.decode()
    assert (
        "contract.pdf"
        in owner.get(reverse("crm:detail", args=[books["supplier"].pk])).content.decode()
    )


def test_counts(books, bill):
    services.add(bill, [pdf(), pdf("b.pdf", PDF + b"b")], books["alice"])
    assert services.attachment_counts([bill]) == {bill.pk: 2}
    assert services.attachment_counts([]) == {}


# --- Customer / supplier labels ---------------------------------------------


def test_contacts_are_called_customer_or_supplier(owner, books):
    services.add(books["supplier"], [pdf("s.pdf")], books["alice"])
    services.add(books["customer"], [pdf("c.pdf", PDF + b"c")], books["alice"])
    page = owner.get(reverse("attachments:archive") + "?view=all").content.decode()
    assert "Supplier" in page and "Customer" in page and ">Contact<" not in page
    sup = owner.get(reverse("attachments:archive") + "?type=crm.contact:supplier").content.decode()
    assert "s.pdf" in sup and "c.pdf" not in sup
    cus = owner.get(reverse("attachments:archive") + "?type=crm.contact:customer").content.decode()
    assert "c.pdf" in cus and "s.pdf" not in cus
    card = owner.get(reverse("crm:detail", args=[books["supplier"].pk])).content.decode()
    assert "from this supplier?" in card


# --- Folders and tags --------------------------------------------------------


def test_clean_tags():
    from ledgerax.attachments.models import clean_tags

    assert clean_tags(" #Tax, tax ,2026,, Insurance  policy ") == [
        "Tax",
        "2026",
        "Insurance policy",
    ]
    assert len(clean_tags(",".join(str(i) for i in range(20)))) == 10
    assert clean_tags(["x" * 60]) == ["x" * 40]


def test_folders_nest_with_unique_names_and_no_loops(books):
    co = books["company"]
    tax = folders.create_folder(co, "Tax", tags="belasting")
    y26 = folders.create_folder(co, "2026", tax)
    vat = folders.create_folder(co, "VAT", y26)
    assert vat.path == "Tax / 2026 / VAT" and vat.depth == 3
    assert set(tax.descendant_ids()) == {tax.pk, y26.pk, vat.pk}
    with pytest.raises(ValidationError, match="already a folder"):
        folders.create_folder(co, "tax")
    folders.create_folder(co, "VAT")  # same name at another level is fine
    with pytest.raises(ValidationError, match="into itself"):
        folders.update_folder(tax, "Tax", vat, "")
    with pytest.raises(ValidationError, match="name"):
        folders.create_folder(co, "  ")
    with pytest.raises(ValidationError, match="another company"):
        folders.create_folder(books["acme_hold"], "x", tax)
    deep = vat
    for i in range(5):
        deep = folders.create_folder(co, f"L{i}", deep)
    with pytest.raises(ValidationError, match="at most 8"):
        folders.create_folder(co, "too deep", deep)
    top = folders.create_folder(co, "Top")
    folders.create_folder(co, "Sub", top)
    with pytest.raises(ValidationError, match="at most 8"):
        folders.update_folder(top, "Top", deep.parent, "")  # Sub would land at level 9


def test_upload_into_folder_with_tags_and_edit_on_a_booked_bill(owner, books, bill):
    co = books["company"]
    folder = folders.create_folder(co, "Suppliers")
    r = owner.post(
        reverse("attachments:upload", args=["purchases.bill", bill.pk]),
        {"files": [pdf()], "folder": folder.pk, "tags": "kpn, Telecom"},
    )
    assert r.status_code == 302
    att = services.for_record(bill).get()
    assert att.folder == folder and att.tags == ["kpn", "Telecom"]
    approve_bill(bill)
    Attachment.objects.filter(pk=att.pk).update(uploaded_at=timezone.now() - dt.timedelta(days=3))
    other = folders.create_folder(co, "Archive 2026")
    r = owner.post(
        reverse("attachments:edit", args=[att.pk]),
        {"folder": other.pk, "tags": "telecom", "note": "Original", "next": "https://evil.example"},
    )
    assert r.url == reverse("attachments:archive") + f"?folder={other.pk}"
    att.refresh_from_db()
    assert (att.folder, att.tags, att.note) == (other, ["telecom"], "Original")
    assert services.lock_reason(att, bill)  # still locked as proof
    page = owner.get(reverse("attachments:edit", args=[att.pk]) + "?next=javascript:alert(1)")
    assert "javascript:" not in page.content.decode()
    assert AuditEvent.objects.filter(action="attachment.edit", object_id=str(att.pk)).exists()


def test_folder_of_another_company_is_refused(owner, books, bill):
    hold_folder = folders.create_folder(books["acme_hold"], "Holding only")
    r = owner.post(
        reverse("attachments:upload", args=["purchases.bill", bill.pk]),
        {"files": [pdf()], "folder": hold_folder.pk},
    )
    assert r.status_code == 404
    assert owner.get(reverse("attachments:folder_edit", args=[hold_folder.pk])).status_code == 404
    with pytest.raises(ValidationError, match="another company"):
        services.add(bill, [pdf()], books["alice"], folder=hold_folder)


def test_folders_are_isolated_between_tenants(client, books):
    f = folders.create_folder(books["company"], "Secret")
    with tenant_context(books["beta"].pk):
        assert not Folder.objects.exists()
    login(client, books["carol"], books["beta_co"])
    assert client.get(reverse("attachments:folder_edit", args=[f.pk])).status_code == 404
    assert "Secret" not in client.get(reverse("attachments:archive")).content.decode()
    assert client.get(reverse("attachments:archive") + f"?folder={f.pk}").status_code == 404


def test_archive_browses_folders_moves_files_and_filters_tags(owner, books, bill):
    co = books["company"]
    contracts = folders.create_folder(co, "Contracts", tags="legal")
    sub = folders.create_folder(co, "Customers", contracts)
    a1 = services.add(bill, [pdf()], books["alice"])[0]
    a2 = services.add(books["customer"], [pdf("nda.pdf", PDF + b"n")], books["alice"], tags="NDA")[
        0
    ]
    url = reverse("attachments:archive")
    root = owner.get(url).content.decode()
    assert "Contracts" in root and "invoice.pdf" in root and "nda.pdf" in root
    r = owner.post(reverse("attachments:move"), {"ids": [a2.pk], "to": sub.pk, "next": url})
    assert r.url == url
    a2.refresh_from_db()
    assert a2.folder == sub
    root = owner.get(url).content.decode()
    assert "nda.pdf" not in root and "invoice.pdf" in root
    inside = owner.get(f"{url}?folder={sub.pk}").content.decode()
    assert "nda.pdf" in inside and "invoice.pdf" not in inside and "Contracts" in inside
    below = owner.get(f"{url}?folder={contracts.pk}&view=all").content.decode()
    assert "nda.pdf" in below and "invoice.pdf" not in below
    by_tag = owner.get(f"{url}?tag=nda").content.decode()
    assert "nda.pdf" in by_tag and "invoice.pdf" not in by_tag
    assert "Contracts" in owner.get(f"{url}?tag=LEGAL").content.decode()
    assert dict(folders.tag_counts(co)) == {"legal": 1, "NDA": 1}
    assert a1.folder is None


def test_folder_create_edit_and_delete_views(owner, books, bill):
    url = reverse("attachments:archive")
    r = owner.post(reverse("attachments:folder_create"), {"name": "Insurance", "tags": "policy"})
    folder = Folder.objects.get(name="Insurance")
    assert r.url == f"{url}?folder={folder.pk}" and folder.tags == ["policy"]
    r = owner.post(reverse("attachments:folder_create"), {"name": "insurance"})
    assert Folder.objects.count() == 1
    child = folders.create_folder(books["company"], "2026", folder)
    r = owner.post(
        reverse("attachments:folder_edit", args=[child.pk]), {"name": "Year 2026", "tags": "x"}
    )
    child.refresh_from_db()
    assert child.name == "Year 2026" and child.parent is None and child.tags == ["x"]
    att = services.add(bill, [pdf()], books["alice"], folder=folder)[0]
    r = owner.post(reverse("attachments:folder_edit", args=[folder.pk]), {"delete": "1"})
    assert "Move the files out" in r.content.decode()
    services.remove(att, books["alice"])
    owner.post(reverse("attachments:folder_edit", args=[folder.pk]), {"delete": "1"})
    assert not Folder.objects.filter(pk=folder.pk).exists()
    att.refresh_from_db()
    assert att.folder is None and att.is_removed


def test_archive_upload_goes_to_the_company_record(owner, books):
    co = books["company"]
    folder = folders.create_folder(co, "Legal")
    r = owner.post(
        reverse("attachments:upload", args=["tenancy.company", co.pk]),
        {"files": [pdf("statutes.pdf")], "folder": folder.pk, "tags": "statutes"},
    )
    assert r.status_code == 302
    att = services.for_record(co).get()
    assert att.folder == folder and att.tags == ["statutes"]
