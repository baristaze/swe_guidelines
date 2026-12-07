"""The tenancy namespace's pure rules."""

import pytest

from acme.om.tenancy.rules import (
    MAX_SLUG_LENGTH,
    SLUG_PATTERN,
    check_email,
    check_org,
    check_time_zone,
    email_digest,
    email_domain,
    fold_email,
    is_platform_email,
    personal_org_name,
    slug_from_name,
    sso_joins,
)


def test_an_address_folds_to_lower_case_all_of_it() -> None:
    """The local part and the domain alike, by Unicode's full mapping, which
    is what `lower(... COLLATE pg_unicode_fast)` gives in the database."""
    assert fold_email("Ann.Lee@Example.TEST") == "ann.lee@example.test"
    assert fold_email("ÜNAL@Örnek.test") == "ünal@örnek.test"
    assert fold_email("İPEK@x.test") == "i\u0307pek@x.test"
    assert fold_email("ann@example.test") == "ann@example.test"


def test_the_email_digest_is_the_sha_256_of_the_folded_address() -> None:
    assert email_digest("ann@example.test") == (
        "eff90234b5c0d7bb3000e7e2faa01214ffecef55617da623def7482021cc124f"
    )
    assert email_digest("Ann@EXAMPLE.test") == email_digest("ann@example.test")
    assert email_digest("ann@example.test") != email_digest("anne@example.test")


@pytest.mark.parametrize(
    "email", ["ann", "ann@", "@example.test", "ann@example", " ann@example.test", "a\\b@x.test"]
)
def test_an_address_of_the_wrong_shape_is_refused(email: str) -> None:
    with pytest.raises(ValueError):
        check_email(email)


def test_the_platforms_own_addresses_are_told_apart() -> None:
    assert is_platform_email("provisioner@platform.acme.invalid")
    assert is_platform_email("Smoke@Platform.Acme.Invalid")
    assert not is_platform_email("provisioner@example.test")


def test_the_domain_of_an_address_is_its_part_after_the_at_in_lower_case() -> None:
    assert email_domain("Ann@Ajax.Example") == "ajax.example"
    assert email_domain("a@b@c.test") == "c.test"


def test_a_single_sign_on_joins_only_an_address_in_a_verified_domain() -> None:
    assert sso_joins("ann@ajax.example", ("ajax.example",))
    assert sso_joins("Ann@AJAX.example", ("Ajax.Example", "other.example"))
    assert not sso_joins("ann@evil.example", ("ajax.example",))
    assert not sso_joins("ann@sub.ajax.example", ("ajax.example",))
    assert not sso_joins("ann@ajax.example", ())


def test_a_slug_nobody_typed_is_the_name_and_a_tail() -> None:
    assert slug_from_name("Dee's Bakery", "abcd1234") == "dee-s-bakery-abcd1234"
    assert slug_from_name("  Café Zürich  ", "x") == "cafe-zurich-x"
    assert slug_from_name("!!!", "abcd1234") == "org-abcd1234"
    long = slug_from_name("a" * 60, "abcd1234")
    assert len(long) == MAX_SLUG_LENGTH and SLUG_PATTERN.fullmatch(long)
    assert SLUG_PATTERN.fullmatch(slug_from_name("a-" * 30, "abcd1234"))


def test_a_personal_org_is_named_after_its_person() -> None:
    assert personal_org_name(" Dee ") == "Dee"
    assert personal_org_name("  ") == "Personal"


@pytest.mark.parametrize(
    ("name", "slug"), [("", None), ("  ", "ok"), ("Cafe", "Cafe"), ("Cafe", "b" * 49)]
)
def test_a_team_org_has_a_name_and_a_well_formed_slug(name: str, slug: str | None) -> None:
    with pytest.raises(ValueError):
        check_org(name, slug)


def test_a_team_org_may_leave_its_slug_to_the_name() -> None:
    check_org("Cafe", None)
    check_org("Cafe", "cafe-2")


@pytest.mark.parametrize("name", ["Europe/Istanbul", "America/Argentina/Buenos_Aires", "UTC"])
def test_a_time_zone_is_an_iana_name(name: str) -> None:
    check_time_zone(name)


@pytest.mark.parametrize(
    "name",
    ["+03:00", "GMT+3 ", "Mars/Olympus_Mons", "../../etc/passwd", "/etc/localtime", "x" * 65],
)
def test_anything_else_is_refused_as_a_time_zone(name: str) -> None:
    with pytest.raises(ValueError):
        check_time_zone(name)
