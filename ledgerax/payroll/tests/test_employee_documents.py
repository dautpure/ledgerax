"""The employee file: document types, filed payslips, retention, comments and access."""

import datetime as dt
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import ProgrammingError, transaction
from django.urls import reverse

from ledgerax.attachments import services as att_services
from ledgerax.attachments.models import Attachment, AttachmentComment, retention_end
from ledgerax.core.rls import tenant_context
from ledgerax.payroll import doc_types, documents, services
from ledgerax.payroll.models import Employee, PayRun
from ledgerax.tenancy.models import Membership

D = Decimal
PDF = b"%PDF-1.7\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


def pdf(name="id.pdf", content=PDF):
    return SimpleUploadedFile(name, content, content_type="application/pdf")


def login(client, user, company):
    client.force_login(user)
    session = client.session
    session["active_company_id"] = company.pk
    session.save()
    return client


@pytest.fixture
def staff(books):
    ops = books["acme_ops"]
    from ledgerax.books.chart import ensure_chart

    ensure_chart(ops)
    return Employee.objects.create(
        account=ops.account,
        company=ops,
        number="007",
        name="Sam Staff",
        start_date=dt.date(2025, 6, 1),
        monthly_salary=D("3000.00"),
        iban="NL91ABNA0417164300",
    )


def _generated(employee, category):
    return att_services.for_record(employee).filter(generated=True, category=category)


def test_booking_files_payslip_pdfs_and_undo_withdraws_them(books, staff):
    ops = books["acme_ops"]
    run = services.prepare(ops, 2026, 1)
    services.book(run, books["alice"])
    (slip_pdf,) = _generated(staff, doc_types.PAYSLIP)
    assert slip_pdf.name == "loonstrook_acme-ops_007_2026-01_v1.pdf"
    assert slip_pdf.note == "Payslip January 2026" and slip_pdf.tags == ["2026"]
    assert (slip_pdf.process, slip_pdf.period, slip_pdf.version) == ("pay-run", "2026-01", 1)
    assert slip_pdf.file.open("rb").read(5) == b"%PDF-"
    # A filed payslip can't be removed by hand.
    assert "undo the pay run" in att_services.lock_reason(slip_pdf, staff)
    with pytest.raises(ValidationError):
        att_services.remove(slip_pdf, books["alice"])

    services.undo(run, books["alice"])
    assert not _generated(staff, doc_types.PAYSLIP).exists()
    slip_pdf.refresh_from_db()
    assert slip_pdf.is_removed  # kept, but withdrawn

    run.payslips.update(notes="Corrected")
    services.book(run, books["alice"])
    (again,) = _generated(staff, doc_types.PAYSLIP)
    # Never overwritten: the new file is version 2 and version 1 is kept.
    assert again.version == 2 and again.name.endswith("_2026-01_v2.pdf")
    assert [a.version for a in att_services.versions(again)] == [2, 1]


def test_pdfs_are_reproducible(books, staff):
    from ledgerax.payroll import pdf as payroll_pdf

    run = services.prepare(books["acme_ops"], 2026, 1)
    slip = run.payslips.select_related("run__company", "employee").get()
    assert payroll_pdf.payslip_pdf(slip) == payroll_pdf.payslip_pdf(slip)


def test_december_and_last_month_file_the_jaaropgave(books, staff):
    ops = books["acme_ops"]
    staff.end_date = dt.date(2026, 2, 28)
    staff.save()
    for month in (1, 2):
        services.book(services.prepare(ops, 2026, month), books["alice"])
    (statement,) = _generated(staff, doc_types.JAAROPGAVE)
    assert statement.name == "jaaropgave_acme-ops_007_2026_v1.pdf"
    assert statement.reference == "jaaropgave:2026" and statement.process == "jaaropgave"
    # Filing again with the same figures adds nothing.
    assert documents.file_jaaropgave(staff, 2026, books["alice"]) is None
    # Undoing the last month withdraws it.
    services.undo(PayRun.objects.get(company=ops, year=2026, month=2), books["alice"])
    assert not _generated(staff, doc_types.JAAROPGAVE).exists()


def test_jaaropgaven_button(client, books, staff):
    ops = books["acme_ops"]
    services.book(services.prepare(ops, 2026, 1), books["alice"])
    login(client, books["alice"], ops)
    r = client.post(reverse("payroll:jaaropgaven_file", args=[2026]))
    assert r.status_code == 302
    assert _generated(staff, doc_types.JAAROPGAVE).count() == 1
    client.post(reverse("payroll:jaaropgaven_file", args=[2026]))
    assert _generated(staff, doc_types.JAAROPGAVE).count() == 1


def test_keep_until_rules():
    class E:
        end_date = None

    e = E()
    today = dt.date(2030, 5, 1)
    # Still employed: rolls with the current year.
    assert doc_types.keep_until(e, doc_types.ID_COPY, today) == dt.date(2035, 12, 31)
    assert doc_types.keep_until(e, doc_types.CONTRACT, today) == dt.date(2037, 12, 31)
    assert doc_types.keep_until(e, doc_types.PAYSLIP, today) is None
    # Left: fixed after the end year.
    e.end_date = dt.date(2028, 6, 30)
    assert doc_types.keep_until(e, doc_types.WAGE_TAX_FORM, today) == dt.date(2033, 12, 31)
    assert doc_types.keep_until(e, "", today) == dt.date(2035, 12, 31)  # untyped = HR file


def test_upload_on_documents_tab_with_type_and_retention(client, books, staff):
    login(client, books["alice"], books["acme_ops"])
    url = reverse("payroll:employee_documents", args=[staff.pk])
    r = client.post(url, {"category": "id_copy", "files": [pdf()], "note": "Passport"})
    assert r.status_code == 302
    att = Attachment.objects.get(category="id_copy")
    assert att.retain_until >= retention_end(dt.date.today())
    page = client.get(url).content.decode()
    assert "Passport" in page and "Copy of ID" in page
    # Unknown or generated types can't be uploaded.
    client.post(url, {"category": "payslip", "files": [pdf("x.pdf", PDF + b"1")]})
    client.post(url, {"category": "nonsense", "files": [pdf("y.pdf", PDF + b"2")]})
    assert Attachment.objects.count() == 1
    with pytest.raises(ValidationError):
        att_services.add(staff, [pdf("z.pdf", PDF + b"3")], books["alice"], category="nonsense")


def test_missing_documents_on_the_employee_list(client, books, staff):
    login(client, books["alice"], books["acme_ops"])
    assert documents.missing_counts([staff])[staff.pk] == [
        "Signed employment or director agreement",
        "Copy of ID",
        "Loonheffingen form",
    ]
    att_services.add(staff, [pdf()], books["alice"], category="id_copy")
    assert "Copy of ID" not in documents.missing_counts([staff])[staff.pk]
    assert "2 missing" in client.get(reverse("payroll:employees")).content.decode()


def test_end_of_employment_extends_retention(books, staff):
    att = att_services.add(staff, [pdf()], books["alice"], category=doc_types.CONTRACT)[0]
    # Pretend the file was kept for less time (only the platform may lower a date).
    Attachment.objects.filter(pk=att.pk).update(retain_until=dt.date(2027, 12, 31))
    assert att_services.extend_retention(staff) == 1
    att.refresh_from_db()
    assert att.retain_until == dt.date(dt.date.today().year + 7, 12, 31)


def test_database_guards_generated_files(books, staff):
    services.book(services.prepare(books["acme_ops"], 2026, 1), books["alice"])
    att = _generated(staff, doc_types.PAYSLIP).get()
    with tenant_context(books["acme"].pk):
        for change in ({"generated": False}, {"reference": "payslip:0"}):
            with pytest.raises(ProgrammingError, match="cannot be changed"), transaction.atomic():
                Attachment.objects.filter(pk=att.pk).update(**change)
        with pytest.raises(ProgrammingError, match="cannot be changed"), transaction.atomic():
            Attachment.objects.filter(pk=att.pk).update(retain_until=dt.date(2027, 1, 1))
        Attachment.objects.filter(pk=att.pk).update(category="payslip")


def test_comments_add_delete_and_access(client, books, staff):
    ops = books["acme_ops"]
    att = att_services.add(staff, [pdf()], books["alice"], category="id_copy")[0]
    login(client, books["alice"], ops)
    url = reverse("payroll:employee_documents", args=[staff.pk])
    client.post(
        reverse("attachments:comment", args=[att.pk]), {"body": "Original seen", "next": url}
    )
    note = AttachmentComment.objects.get()
    assert note.author == books["alice"] and note.account_id == books["acme"].pk
    assert "Original seen" in client.get(url).content.decode()
    client.post(reverse("attachments:comment", args=[att.pk]), {"body": "   "})
    assert AttachmentComment.objects.count() == 1

    # Bob is a member of Ops: no payroll, so no employee files and no comments.
    login(client, books["bob"], ops)
    assert client.get(url).status_code == 403
    r = client.post(reverse("attachments:comment", args=[att.pk]), {"body": "hi"})
    assert r.status_code == 404
    assert client.post(reverse("attachments:comment_delete", args=[note.pk])).status_code == 404

    # Only the author may delete a comment.
    Membership.objects.filter(company=ops, user=books["bob"]).update(role=Membership.Role.OWNER)
    client.post(reverse("attachments:comment_delete", args=[note.pk]))
    assert AttachmentComment.objects.count() == 1
    login(client, books["alice"], ops)
    client.post(reverse("attachments:comment_delete", args=[note.pk]))
    assert not AttachmentComment.objects.exists()


def test_comments_are_isolated_between_tenants(client, books, staff):
    att = att_services.add(staff, [pdf()], books["alice"], category="id_copy")[0]
    att_services.add_comment(att, books["alice"], "Private")
    with tenant_context(books["beta"].pk):
        assert not AttachmentComment.objects.exists()
    with tenant_context(books["acme"].pk):
        assert AttachmentComment.objects.count() == 1
    with (
        tenant_context(books["beta"].pk),
        pytest.raises(ProgrammingError, match="row-level security"),
        transaction.atomic(),
    ):
        AttachmentComment.objects.create(account_id=books["acme"].pk, attachment=att, body="x")
    login(client, books["carol"], books["beta_co"])
    assert (
        client.post(reverse("attachments:comment", args=[att.pk]), {"body": "x"}).status_code == 404
    )


def test_payroll_section_only_for_payroll_roles(client, books, staff):
    ops = books["acme_ops"]
    login(client, books["alice"], ops)
    page = client.get(reverse("web:dashboard")).content.decode()
    assert ">Payroll</p>" in page and "Payslips &amp; wage tax" in page
    login(client, books["bob"], ops)
    page = client.get(reverse("web:dashboard")).content.decode()
    assert ">Payroll</p>" not in page and "Timesheets" in page


def test_payroll_screens_render(client, books, staff):
    ops = books["acme_ops"]
    services.book(services.prepare(ops, 2026, 1), books["alice"])
    login(client, books["alice"], ops)
    for url in (
        reverse("payroll:payslip_list") + "?year=2026",
        reverse("payroll:jaaropgaven_current"),
        reverse("payroll:wkr_current"),
        reverse("payroll:salary_checks_current"),
        reverse("payroll:employee", args=[staff.pk]),
        reverse("payroll:employee_documents", args=[staff.pk]),
        reverse("payroll:employees"),
    ):
        r = client.get(url)
        assert r.status_code == 200, url
    page = client.get(reverse("payroll:employee_payslips", args=[staff.pk]) + "?year=2026")
    html = page.content.decode()
    assert "January 2026" in html and ">PDF</a>" in html
    assert "State pension age (AOW)" in html
    docs = client.get(reverse("payroll:employee_documents", args=[staff.pk])).content.decode()
    assert "loonstrook_" not in docs  # filed payslips live on their own tab


def test_employee_tabs_render_with_real_figures(client, books, staff):
    ops = books["acme_ops"]
    for month in (1, 2):
        services.book(services.prepare(ops, 2026, month), books["alice"])
    services.prepare(ops, 2026, 3)
    login(client, books["alice"], ops)
    page = client.get(reverse("payroll:employee_payslips", args=[staff.pk]) + "?year=2026")
    html = page.content.decode()
    assert page.status_code == 200
    assert "January 2026" in html and "March 2026" in html and "Draft" in html
    assert "2 booked" in html and "Download all (ZIP)" in html
    for name in ("payroll:employee", "payroll:employee_jaaropgaven", "payroll:employee_wkr"):
        assert client.get(reverse(name, args=[staff.pk])).status_code == 200, name
    assert (
        "Latest payslip (Feb 2026)"
        in client.get(reverse("payroll:employee", args=[staff.pk])).content.decode()
    )


def test_payslips_zip(client, books, staff):
    import io
    import zipfile

    ops = books["acme_ops"]
    services.book(services.prepare(ops, 2026, 1), books["alice"])
    login(client, books["alice"], ops)
    r = client.get(reverse("payroll:employee_payslips_zip", args=[staff.pk, 2026]))
    assert r.status_code == 200 and r["Content-Type"] == "application/zip"
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert names == ["loonstrook_acme-ops_007_2026-01_v1.pdf"]
    login(client, books["bob"], ops)
    assert (
        client.get(reverse("payroll:employee_payslips_zip", args=[staff.pk, 2026])).status_code
        == 403
    )


def test_jaaropgave_tab_saves_pdf(client, books, staff):
    ops = books["acme_ops"]
    services.book(services.prepare(ops, 2026, 1), books["alice"])
    login(client, books["alice"], ops)
    client.post(reverse("payroll:employee_jaaropgave_file", args=[staff.pk, 2026]))
    assert _generated(staff, doc_types.JAAROPGAVE).count() == 1
    html = client.get(reverse("payroll:employee_jaaropgaven", args=[staff.pk])).content.decode()
    assert "Jaaropgave 2026" in html and "Update PDF" in html


def test_wkr_perks_per_employee_count_in_the_company_budget(client, books, staff):
    from ledgerax.payroll.models import WkrBenefit

    ops = books["acme_ops"]
    login(client, books["alice"], ops)
    url = reverse("payroll:employee_wkr", args=[staff.pk])
    client.post(
        url,
        {
            "date": "2026-12-04",
            "description": "Christmas hamper",
            "kind": "free_space",
            "amount": "75.00",
        },
    )
    client.post(
        url, {"date": "2026-03-14", "description": "Gym", "kind": "targeted", "amount": "240.00"}
    )
    client.post(
        url, {"date": "2026-03-14", "description": "Bad", "kind": "targeted", "amount": "-1"}
    )
    assert WkrBenefit.objects.count() == 2
    o = services.wkr_overview(ops, 2026)
    assert o.employee_perks == D("75.00") and o.used == D("75.00")
    html = client.get(url + "?year=2026").content.decode()
    assert "Christmas hamper" in html and "€ 315,00" in html
    gym = WkrBenefit.objects.get(description="Gym")
    client.post(reverse("payroll:employee_wkr_remove", args=[staff.pk, gym.pk]))
    assert WkrBenefit.objects.count() == 1


def test_wkr_benefits_are_isolated_between_tenants(books, staff):
    from ledgerax.payroll.models import WkrBenefit

    WkrBenefit.objects.create(
        account=staff.account,
        employee=staff,
        date=dt.date(2026, 1, 5),
        description="x",
        amount=D("10"),
    )
    with tenant_context(books["beta"].pk):
        assert not WkrBenefit.objects.exists()
    with tenant_context(books["acme"].pk):
        assert WkrBenefit.objects.count() == 1


def test_iban_check_and_save_stays_on_the_employee(client, books, staff):
    from ledgerax.payroll.forms import iban_is_valid

    assert iban_is_valid("NL91 ABNA 0417 1643 00") and not iban_is_valid("NL92ABNA0417164300")
    login(client, books["alice"], books["acme_ops"])
    html = client.get(reverse("payroll:employee", args=[staff.pk])).content.decode()
    assert "Valid IBAN" in html and "Save changes" in html
