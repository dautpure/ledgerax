"""My processes (own folders), the folder side panel and Documents → By process."""

import datetime as dt
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from ledgerax.attachments import services as attachments
from ledgerax.core.rls import tenant_context
from ledgerax.processes import documents, lists
from ledgerax.processes.catalogue import BY_CODE
from ledgerax.processes.models import MAX_DEPTH, ProcessFolder, ProcessFolderItem
from ledgerax.processes.services import ProcessRow, year_strip

PDF = b"%PDF-1.4\n%test\n"


@pytest.fixture
def root(two_tenants):
    """Alice's "My processes" in Acme."""
    return lists.root_for(two_tenants["alice"], two_tenants["acme"])


def _login(client, user, company):
    client.force_login(user)
    session = client.session
    session["active_company_id"] = company.pk
    session.save()


# --- Service ----------------------------------------------------------------------


def test_root_is_made_once_and_unsaved_when_read_only(two_tenants, root):
    assert root.pk and root.is_root and root.name == "My processes"
    assert lists.root_for(two_tenants["alice"], two_tenants["acme"]) == root
    ghost = lists.root_for(two_tenants["bob"], two_tenants["acme"], create=False)
    assert ghost.pk is None and lists.build_tree(ghost, {}).children == []
    assert not ProcessFolder.objects.filter(user=two_tenants["bob"]).exists()


def test_folders_nest_rename_reorder_and_delete(root):
    month = lists.create_folder(root, "  Month-end   routine ")
    year = lists.create_folder(root, "Year-end")
    assert month.name == "Month-end routine" and [month.position, year.position] == [1, 2]
    node = month
    for level in range(2, MAX_DEPTH + 1):
        node = lists.create_folder(node, f"Level {level}")
    with pytest.raises(ValidationError):
        lists.create_folder(node, "Too deep")
    with pytest.raises(ValidationError):
        lists.create_folder(root, "   ")
    lists.move_folder(year, -1)
    assert list(root.children.values_list("name", flat=True)) == ["Year-end", "Month-end routine"]
    lists.rename(root, "Chandra's lists")
    with pytest.raises(ValidationError):
        lists.delete(root)
    lists.delete(month)
    assert not ProcessFolder.objects.filter(name__startswith="Level").exists()


def test_processes_are_placed_once_and_reordered(two_tenants, root):
    month = lists.create_folder(root, "Month-end")
    other = lists.create_folder(root, "Other")
    assert lists.add_process(month, "vat-return") is True
    assert lists.add_process(month, "vat-return") is False
    assert lists.add_process(month, "import-bank") is True
    with pytest.raises(ValidationError):
        lists.add_process(month, "no-such-process")
    added, removed = lists.place(
        two_tenants["alice"], two_tenants["acme"], "vat-return", {other.pk}
    )
    assert (added, removed) == (1, 1)
    assert list(month.items.values_list("process_code", flat=True)) == ["import-bank"]
    lists.add_process(month, "reconcile-bank")
    first = month.items.get(process_code="import-bank")
    lists.move_item(first, 1)
    assert list(month.items.values_list("process_code", flat=True)) == [
        "reconcile-bank",
        "import-bank",
    ]


def test_tree_counts_due_and_hides_processes_that_do_not_apply(root):
    month = lists.create_folder(root, "Month-end")
    sub = lists.create_folder(month, "VAT")
    lists.add_process(month, "import-bank")
    lists.add_process(month, "pay-run")  # not on the board below
    lists.add_process(sub, "vat-return")
    rows = {
        "import-bank": ProcessRow(BY_CODE["import-bank"], "ongoing", "Weekly", ""),
        "vat-return": ProcessRow(BY_CODE["vat-return"], "overdue", "Overdue", ""),
    }
    tree = lists.build_tree(root, rows)
    node = tree.find(month.pk)
    assert node is not None and node.hidden == 1 and node.count == 2 and node.due == 1
    assert [n.folder.name for n in tree.path(sub.pk)] == ["My processes", "Month-end", "VAT"]
    assert [n.folder.name for n in tree.flat()] == ["Month-end", "VAT"]
    assert node.key == f"my-{month.pk}"


def test_year_strip_marks_done_overdue_and_open_months(two_tenants):
    from ledgerax.compliance.models import ComplianceTask

    co = two_tenants["acme_ops"]
    today = dt.date(2026, 6, 15)

    def task(month, status):
        return ComplianceTask.objects.create(
            account=co.account,
            company=co,
            kind=ComplianceTask.Kind.VAT,
            title=f"VAT {month}",
            due_date=dt.date(2026, month, 28),
            status=status,
        )

    tasks = [
        task(1, ComplianceTask.Status.DONE),
        task(4, ComplianceTask.Status.OPEN),
        task(7, ComplianceTask.Status.OPEN),
    ]
    row = ProcessRow(BY_CODE["vat-return"], "overdue", "", "", tasks=tasks)
    strip = year_strip([row], today)
    assert [strip[0].state, strip[3].state, strip[6].state, strip[1].state] == [
        "done",
        "overdue",
        "open",
        "empty",
    ]
    assert strip[5].current and strip[6].open == 1


# --- Isolation ---------------------------------------------------------------------


def test_folders_are_private_to_the_user_and_the_account(two_tenants, root):
    folder = lists.create_folder(root, "Secret routine")
    lists.add_process(folder, "vat-return")
    acme, beta = two_tenants["acme"], two_tenants["beta"]
    with tenant_context(acme.pk, two_tenants["bob"].pk):
        assert not ProcessFolder.objects.exists()
        assert not ProcessFolderItem.objects.exists()
    with tenant_context(beta.pk, two_tenants["carol"].pk):
        assert not ProcessFolder.objects.exists()
        assert not ProcessFolderItem.objects.exists()
    with tenant_context(acme.pk, two_tenants["alice"].pk):
        assert ProcessFolder.objects.count() == 2
        assert ProcessFolderItem.objects.count() == 1


def test_other_users_cannot_open_or_change_a_folder(client, two_tenants, root):
    folder = lists.create_folder(root, "Secret routine")
    item_pk = ProcessFolderItem.objects.create(
        account=folder.account, folder=folder, process_code="import-bank"
    ).pk
    _login(client, two_tenants["bob"], two_tenants["acme_ops"])
    url = reverse("processes:index")
    assert client.get(f"{url}?folder=my-{folder.pk}").status_code == 404
    assert "Secret routine" not in client.get(url).content.decode()
    r = client.post(reverse("processes:folder_rename", args=[folder.pk]), {"name": "Mine now"})
    assert r.status_code == 404
    assert client.post(reverse("processes:item_remove", args=[item_pk])).status_code == 404
    _login(client, two_tenants["carol"], two_tenants["beta_co"])
    assert client.post(reverse("processes:folder_delete", args=[folder.pk])).status_code == 404
    folder.refresh_from_db()
    assert folder.name == "Secret routine"


# --- Screens -----------------------------------------------------------------------


def test_folders_flyout_opens_from_the_sidebar(client, two_tenants):
    _login(client, two_tenants["alice"], two_tenants["acme_ops"])
    page = client.get(reverse("processes:index")).content.decode()
    assert 'id="process-explorer"' not in page  # not always on the page
    assert "data-process-flyout-toggle" in page and 'id="process-flyout"' in page
    url = reverse("processes:explorer")
    html = client.get(url, HTTP_HX_REQUEST="true").content.decode()
    assert 'id="process-explorer"' in html and "My processes" in html
    assert "Standard processes" in html and "?folder=sec-accounting" in html
    assert client.get(url).url == reverse("processes:index")
    section = client.get(reverse("processes:index") + "?folder=sec-accounting").content
    assert b"Two ways to start" in section and b"Accounting timeline" in section
    assert client.get(reverse("processes:index") + "?folder=sec-nope").status_code == 404
    assert client.get(reverse("processes:index") + "?folder=my-x").status_code == 404


def test_make_fill_and_tidy_a_folder(client, two_tenants):
    _login(client, two_tenants["alice"], two_tenants["acme_ops"])
    r = client.post(reverse("processes:folder_new"), {"name": "Month-end routine"})
    folder = ProcessFolder.objects.get(name="Month-end routine")
    assert r.url == reverse("processes:index") + f"?folder=my-{folder.pk}"
    picker = client.get(reverse("processes:folder_add", args=[folder.pk]), HTTP_HX_REQUEST="true")
    assert b"Add processes to" in picker.content and b"import-bank" in picker.content
    client.post(
        reverse("processes:folder_add", args=[folder.pk]),
        {"code": ["import-bank", "vat-return", "not-a-process"]},
    )
    assert set(folder.items.values_list("process_code", flat=True)) == {"import-bank", "vat-return"}
    client.post(reverse("processes:folder_new"), {"name": "Before VAT", "parent": folder.pk})
    page = client.get(r.url).content.decode()
    assert "Import bank statements" in page and "Before VAT" in page and "This list" in page
    item = folder.items.get(process_code="vat-return")
    client.post(reverse("processes:item_move", args=[item.pk]), {"step": "up"})
    assert folder.items.values_list("process_code", flat=True)[0] == "vat-return"
    client.post(reverse("processes:item_remove", args=[item.pk]))
    assert not folder.items.filter(process_code="vat-return").exists()
    client.post(reverse("processes:folder_rename", args=[folder.pk]), {"name": "Monthly"})
    folder.refresh_from_db()
    assert folder.name == "Monthly"
    r = client.post(reverse("processes:folder_delete", args=[folder.pk]))
    assert r.url == reverse("processes:index")
    assert not ProcessFolder.objects.filter(parent__isnull=False).exists()


def test_add_to_my_processes_from_a_card(client, two_tenants):
    _login(client, two_tenants["alice"], two_tenants["acme_ops"])
    root = lists.root_for(two_tenants["alice"], two_tenants["acme"])
    a = lists.create_folder(root, "A")
    b = lists.create_folder(root, "B")
    lists.add_process(a, "vat-return")
    url = reverse("processes:pick", args=["vat-return"])
    html = client.get(url, HTTP_HX_REQUEST="true").content.decode()
    assert "Add “File the VAT return” to my processes" in html
    assert f'value="{a.pk}" checked' in html and f'value="{b.pk}" checked' not in html
    nxt = reverse("processes:index") + "?folder=sec-accounting"
    r = client.post(url, {"folder": [b.pk], "new_folder": "Quarterly", "next": nxt})
    assert r.url == nxt
    homes = ProcessFolderItem.objects.filter(process_code="vat-return")
    assert sorted(i.folder.name for i in homes) == ["B", "Quarterly"]
    assert client.get(reverse("processes:pick", args=["nope"])).status_code == 404


def test_read_only_role_may_keep_own_list(client, two_tenants):
    from ledgerax.tenancy.models import Membership

    Membership.objects.filter(user=two_tenants["bob"]).update(role=Membership.Role.READ_ONLY)
    _login(client, two_tenants["bob"], two_tenants["acme_ops"])
    client.post(reverse("processes:folder_new"), {"name": "Watch list"})
    assert ProcessFolder.objects.filter(user=two_tenants["bob"], name="Watch list").exists()


# --- Generated documents -----------------------------------------------------------


def _payslip(employee, content, period="2026-03"):
    return attachments.file_generated(
        employee,
        content,
        document="loonstrook",
        period=period,
        reference=f"payslip:{period}",
        process="pay-run",
        note=f"Payslip {period}",
        subject=employee.number,
    )


@pytest.fixture
def employee(two_tenants):
    from ledgerax.payroll.models import Employee

    co = two_tenants["acme_ops"]
    return Employee.objects.create(
        account=co.account,
        company=co,
        number="007",
        name="Ada Lovelace",
        start_date=dt.date(2026, 1, 1),
        monthly_salary=Decimal("3000.00"),
        iban="NL91ABNA0417164300",
    )


def test_documents_group_versions_and_tree(two_tenants, employee):
    _payslip(employee, PDF + b"1")
    _payslip(employee, PDF + b"2")
    _payslip(employee, PDF + b"x", period="2026-04")
    files = documents.visible(two_tenants["acme_ops"], ["pay-run"], sees_payroll=True)
    assert files.count() == 3
    assert not documents.visible(two_tenants["acme_ops"], ["pay-run"], sees_payroll=False).exists()
    (doc,) = documents.documents(files.filter(period="2026-03"))
    assert [v.file.version for v in doc.versions] == [2, 1]
    assert [v.state for v in doc.versions] == ["current", "replaced"]
    assert doc.versions[1].replaced_by == 2
    (section,) = documents.tree(files)
    assert section.title == "Payroll" and section.files == 3
    (year,) = section.processes[0].years
    assert [p.label for p in year.periods] == ["Apr 2026", "Mar 2026"]
    assert documents.period_label("2026-Q4") == "Q4 2026"
    assert documents.period_label("2026") == "2026"


def test_documents_by_process_page_and_panel(client, two_tenants, employee):
    _payslip(employee, PDF + b"1")
    _payslip(employee, PDF + b"2")
    _login(client, two_tenants["alice"], two_tenants["acme_ops"])
    html = client.get(reverse("processes:documents")).content.decode()
    assert "By process" in html and "Mar 2026" in html
    assert "loonstrook_007_2026-03_v2.pdf" in html and "Replaced by v2" in html
    panel = client.get(reverse("processes:detail", args=["pay-run"]), HTTP_HX_REQUEST="true")
    assert b"Documents it made" in panel.content and b"_v2.pdf" in panel.content
    assert b"By process" in client.get(reverse("attachments:archive")).content
    _login(client, two_tenants["carol"], two_tenants["beta_co"])
    assert b"loonstrook" not in client.get(reverse("processes:documents")).content
