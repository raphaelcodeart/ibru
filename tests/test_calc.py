from datetime import date
from decimal import Decimal

import pytest

from app.services.calc import (
    MoneyError,
    allocate,
    format_euro,
    format_unit_value,
    iban_is_valid,
    parse_euro,
    parse_period,
    units_from_loss,
)


def test_example_from_the_brief():
    # 1.000 IBRU, 10.000 € of profit -> 10 € per IBRU; 6 IBRU -> 60 €.
    holdings = {1: 6, 2: 994}
    a = allocate(1_000_000, holdings)
    assert a.total_units == 1000
    assert a.unit_value == Decimal("10")
    assert a.amounts[1] == 6000
    assert a.amounts[2] == 994_000
    assert a.residual_cents == 0


def test_loss_to_units():
    assert units_from_loss(300_000, 50_000) == (6, 0)
    assert units_from_loss(320_000, 50_000) == (6, 20_000)
    assert units_from_loss(49_999, 50_000) == (0, 49_999)
    assert units_from_loss(0, 50_000) == (0, 0)


def test_rounding_never_pays_more_than_exists_and_rest_is_carried():
    a = allocate(10_000, {1: 1, 2: 1, 3: 1})  # 100 € over 3 IBRU
    assert a.amounts == {1: 3333, 2: 3333, 3: 3333}
    assert a.distributed_cents == 9999
    assert a.residual_cents == 1
    assert a.distributed_cents + a.residual_cents == 10_000


@pytest.mark.parametrize("profit", [1, 7, 99_999, 1_234_567, 10_000_001])
def test_conservation(profit):
    holdings = {i: (i * 7) % 13 + 1 for i in range(1, 200)}
    a = allocate(profit, holdings)
    assert a.distributed_cents + a.residual_cents == profit
    assert a.residual_cents < len(holdings)
    for cid, units in holdings.items():  # proportional within one cent
        exact = profit * units / a.total_units
        assert exact - 1 < a.amounts[cid] <= exact


def test_zero_or_negative_holdings_get_nothing():
    a = allocate(1000, {1: 0, 2: -3, 3: 2})
    assert a.amounts == {3: 1000}


def test_no_units_keeps_everything_for_next_month():
    a = allocate(5000, {})
    assert a.distributed_cents == 0 and a.residual_cents == 5000


@pytest.mark.parametrize(("raw", "cents"), [
    ("3000", 300_000), ("3.000", 300_000), ("3.000,50", 300_050), ("3000,5", 300_050),
    ("3000.50", 300_050), ("€ 1 200", 120_000), ("1.234.567,89", 123_456_789), ("0,01", 1),
])
def test_parse_euro(raw, cents):
    assert parse_euro(raw) == cents


@pytest.mark.parametrize("raw", ["", "abc", "1,234", "10,555"])
def test_parse_euro_rejects(raw):
    if raw == "1,234":  # comma = decimals, three decimals -> rejected
        with pytest.raises(MoneyError):
            parse_euro(raw)
        return
    with pytest.raises(MoneyError):
        parse_euro(raw)


def test_formatting():
    assert format_euro(123_456_78) == "123.456,78 €"
    assert format_euro(-500) == "−5,00 €"
    assert format_euro(Decimal(300000)) == "3.000,00 €"  # SQL SUM() gives Decimal
    assert format_unit_value(Decimal("10")) == "10,00 €"
    assert format_unit_value(Decimal("3.333333")) == "3,3333 €"


def test_iban():
    assert iban_is_valid("IT60 X054 2811 1010 0000 0123 456")
    assert not iban_is_valid("IT60X0542811101000000123457")
    assert not iban_is_valid("IT60X05428")


def test_period():
    assert parse_period("2026-11") == date(2026, 11, 1)
    assert parse_period("3/2027") == date(2027, 3, 1)
    with pytest.raises(ValueError):
        parse_period("2026-13")


def test_page_helper_keeps_filters_and_clamps():
    from starlette.requests import Request
    from app.web import Page

    def req(qs: str) -> Request:
        return Request({"type": "http", "query_string": qs.encode(), "headers": [], "method": "GET", "path": "/x"})

    p = Page(req("tipo=ACCREDITO&pt=3"), range(120), param="pt", per=25, anchor="transazioni")
    assert (p.page, p.pages, p.first, p.last, len(p)) == (3, 5, 51, 75, 25)
    assert p.url(4) == "?tipo=ACCREDITO&pt=4#transazioni"
    assert p.window() == [1, 2, 3, 4, 5]
    big = Page(req("page=10"), range(1000), per=10)
    assert big.window() == [1, None, 8, 9, 10, 11, 12, None, 100]
    assert Page(req("page=999"), range(30), per=10).page == 3          # beyond the end -> last page
    assert Page(req("page=abc"), range(30), per=10).page == 1          # garbage -> first page
    empty = Page(req(""), [], per=10)
    assert not empty and empty.first == 0 and empty.pages == 1
