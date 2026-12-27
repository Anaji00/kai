"""
Browser checks against a running stack (see stack.sh): what only shows up in a real page, such as sessions
that expire, what stays on a shared device, and staff screens that must not save or carry over the wrong thing.

Needs `pip install playwright`. Set E2E_CHROMIUM to use a Chromium that is already installed.
"""
import os
import re
import sys
import time

from playwright.sync_api import expect, sync_playwright

from common import ADMIN_EMAIL, ADMIN_PASSWORD, BASE_URL, booking_payload, latest_otp, new_reference, unique

CRM = f"{BASE_URL}/api/v1/sidecar/crm"
PORTAL_PAGES = (
    "/portal", "/portal/crm", "/portal/drafts", "/portal/emails", "/portal/campaigns", "/portal/calendar",
    "/portal/travel-logistics", "/portal/vendors", "/portal/leads", "/portal/reconciliation", "/portal/staff",
)
QUESTION = "dialog:has(#portal-question-title)"
CHECKS = []
ADDED = []


def check(fn):
    CHECKS.append(fn)
    return fn


def csrf(context):
    return next(c["value"] for c in context.cookies() if c["name"] == "kai_csrf_token")


def sign_in(context):
    page = context.new_page()
    page.goto(f"{BASE_URL}/portal/login")
    page.fill("input[type=email]", ADMIN_EMAIL)
    page.fill("input[type=password]", ADMIN_PASSWORD)
    page.click("button[type=submit]")
    page.wait_for_url(re.compile(r"/portal(?!/login)"))
    page.wait_for_load_state("networkidle")
    return page


def add_guest(context, retreat="cozumel-2027", **fields):
    name = fields.pop("name", f"Browser {unique()}")
    res = context.request.post(f"{CRM}/trips", headers={"Origin": BASE_URL, "X-KAI-CSRF-Token": csrf(context)}, data={
        "client_name": name, "client_email": f"{unique('b.')}@example.com", "client_phone": f"+1713{int(time.time() * 1000) % 10**7:07d}",
        "total_investment": 2500, "sanctuary_slug": retreat, **fields,
    })
    assert res.ok, res.text()
    ADDED.append(res.json()["id"])
    return name


def remove_added_guests(context):
    """Gives the places back, so the checks can run again on the same stack."""
    while ADDED:
        context.request.delete(f"{CRM}/trips/{ADDED.pop()}", headers={"Origin": BASE_URL, "X-KAI-CSRF-Token": csrf(context)})


def open_crm(page, tab):
    page.goto(f"{BASE_URL}/portal/crm")
    page.get_by_role("button", name=tab, exact=True).click()


def writes_of(page):
    seen = []
    page.on("request", lambda r: seen.append(f"{r.method} {r.url}") if r.method not in ("GET", "HEAD") and "/api/" in r.url else None)
    return seen


@check
def every_staff_page_opens_without_errors(context):
    page = sign_in(context)
    errors = []
    # Map tiles come from another site and may be blocked where this runs.
    page.on("response", lambda r: errors.append(f"{r.status} {r.url}") if r.status >= 400 and r.url.startswith(BASE_URL) else None)
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("dialog", lambda d: (errors.append(f"browser pop-up: {d.message}"), d.dismiss()))
    for path in PORTAL_PAGES:
        page.goto(BASE_URL + path)
        page.wait_for_timeout(1500)
        text = page.locator("body").inner_text()
        assert not re.search(r"\bundefined\b|\bNaN\b|\[object Object\]", text), path
        assert not re.search(r"nervous.system|vagal|circadian|somatic protocol|sanctuary intelligence", text, re.I), path
    assert not errors, errors


@check
def an_invalid_session_ends_at_the_sign_in_page(context):
    context.add_cookies([
        {"name": name, "value": "not-a-real-token", "url": BASE_URL} for name in ("kai_access_token", "kai_refresh_token")
    ])
    page = context.new_page()
    visits = []
    page.on("framenavigated", lambda f: visits.append(f.url) if f == page.main_frame else None)
    page.goto(f"{BASE_URL}/portal/crm")
    page.wait_for_url(re.compile("/portal/login"))
    page.wait_for_timeout(1500)
    assert "/portal/login" in page.url and len(visits) <= 4, visits


@check
def an_expired_session_renews_once_for_all_tabs(context):
    page = sign_in(context)
    other = context.new_page()
    refreshes = []
    context.on("request", lambda r: refreshes.append(r.url) if r.url.endswith("/api/auth/operator/refresh") else None)
    context.clear_cookies(name="kai_access_token")
    page.goto(f"{BASE_URL}/portal/crm", wait_until="commit")
    other.goto(f"{BASE_URL}/portal/drafts", wait_until="commit")
    page.wait_for_timeout(4000)
    for tab in (page, other):
        assert "/portal/login" not in tab.url, tab.url
        tab.reload()
        tab.wait_for_timeout(1000)
        assert "/portal/login" not in tab.url, tab.url
    assert 1 <= len(refreshes) <= 2, refreshes
    assert context.request.get(f"{CRM}/trips").status == 200


@check
def a_guest_leaves_nothing_on_a_shared_device(context):
    reference = new_reference()
    booked = booking_payload(reference=reference)
    assert context.request.post(f"{BASE_URL}/api/v1/bookings", data=booked).status == 201
    for ending in ("sign out", "session ended"):
        context.clear_cookies()
        assert context.request.post(f"{BASE_URL}/api/auth/guest/request-access", data={"email": booked["email"], "booking_reference": reference}).ok
        code = latest_otp(booked["email"])
        assert context.request.post(f"{BASE_URL}/api/auth/guest/verify", data={"email": booked["email"], "booking_reference": reference, "otp": code}).ok
        page = context.new_page()
        page.goto(f"{BASE_URL}/my-retreat")
        saved = "Object.keys(localStorage).filter(k => k === 'kai_guest_session_me' || k.startsWith('kai_proposal_'))"
        page.wait_for_function(f"{saved}.length > 0")
        if ending == "sign out":
            page.get_by_role("button", name=re.compile("sign out", re.I)).first.click()
        else:
            # Still well signed, so the page opens, but the server no longer accepts it.
            guest_csrf = next(c["value"] for c in context.cookies() if c["name"] == "kai_guest_csrf_token")
            session = context.cookies()
            context.request.post(f"{BASE_URL}/api/auth/guest/logout", headers={"Origin": BASE_URL, "X-KAI-CSRF-Token": guest_csrf})
            context.add_cookies(session)
            page.reload()
        page.wait_for_url(re.compile("/my-retreat/login"))
        assert page.evaluate(saved) == [], ending
        page.close()


@check
def looking_at_a_guest_saves_nothing(context):
    page = sign_in(context)
    name = add_guest(context)
    open_crm(page, "Guests")
    row = page.locator("tbody tr", has=page.get_by_text(name))
    writes = writes_of(page)
    for cell in row.locator("input:not([type=checkbox]), textarea").all():
        cell.click()
        page.keyboard.press("Tab")
    page.wait_for_timeout(800)
    assert not writes, writes


@check
def one_guests_notes_never_show_for_the_next(context):
    page = sign_in(context)
    first, second = add_guest(context), add_guest(context)
    open_crm(page, "Guests")
    page.get_by_text(first).first.click()
    note = page.locator("textarea:visible").first
    note.fill("Private note about the first guest")
    page.get_by_label("Close Drawer").click()
    page.wait_for_timeout(300)
    question = page.locator(QUESTION)
    if question.count():
        question.get_by_role("button").last.click()
    page.get_by_text(second).first.click()
    page.wait_for_timeout(1200)
    assert "Private note" not in "".join(t.input_value() for t in page.locator("textarea:visible").all())


@check
def a_failed_save_says_so_on_the_page(context):
    page = sign_in(context)
    name = add_guest(context)
    popups = []
    page.on("dialog", lambda d: (popups.append(d.message), d.dismiss()))
    open_crm(page, "Guests")
    status = page.get_by_label(f"Status for {name}")
    before = status.input_value()
    page.route("**/api/v1/sidecar/crm/**", lambda route: route.fulfill(status=409, json={"detail": "This retreat is full."})
               if route.request.method not in ("GET", "HEAD") else route.continue_())
    # No payment and no health question, so the change is saved without asking first.
    status.select_option(label="Inquiry")
    expect(page.get_by_text("This retreat is full.").first).to_be_visible()
    expect(status).to_have_value(before)
    assert not popups, popups


@check
def deleting_asks_in_kais_own_window(context):
    page = sign_in(context)
    name = add_guest(context)
    open_crm(page, "Guests")
    writes = writes_of(page)
    row = page.locator("tbody tr", has=page.get_by_text(name))
    row.get_by_title("Delete booking").click()
    page.locator(QUESTION).get_by_role("button", name="Cancel").click()
    expect(row).to_be_visible()
    assert not writes, writes


@check
def a_retreats_diet_list_belongs_to_that_retreat(context):
    page = sign_in(context)
    here = add_guest(context, "cozumel-2027", dietary_requirements="Vegan")
    there = add_guest(context, "nosara-2027", dietary_requirements="No shellfish")
    open_crm(page, "Retreats")
    for place, mine, other in (("Cozumel", here, there), ("Nosara", there, here)):
        page.locator("main button", has_text=re.compile(place, re.I)).last.click()
        page.get_by_role("button", name="Diets and allergies").click()
        expect(page.get_by_text(mine).first).to_be_visible()
        assert page.get_by_text(other).count() == 0, place


@check
def pasting_a_confirmation_opens_one_window(context):
    page = sign_in(context)
    page.goto(f"{BASE_URL}/portal/crm")
    page.get_by_role("button", name="Paste confirmation").first.click()
    expect(page.get_by_role("dialog")).to_have_count(1)


def main():
    failures = 0
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("E2E_CHROMIUM") or None)
        for fn in CHECKS:
            start = time.perf_counter()
            name = fn.__name__.replace("_", " ")
            context = browser.new_context(viewport={"width": 1440, "height": 950})
            try:
                fn(context)
                print(f"PASS  {name} ({time.perf_counter() - start:.1f}s)")
            except Exception as error:
                failures += 1
                # Playwright adds the whole page to its message; the first lines say what went wrong.
                reason = "\n      ".join((str(error) or repr(error)).splitlines()[:4])
                print(f"FAIL  {name} ({time.perf_counter() - start:.1f}s)\n      {reason}")
            finally:
                remove_added_guests(context)
                context.close()
        browser.close()
    print(f"\n{len(CHECKS) - failures}/{len(CHECKS)} browser checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
