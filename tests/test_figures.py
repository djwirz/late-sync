from datetime import date
from xml.etree import ElementTree

from late_sync.config import NOT_MEDICAL
from late_sync.figures import Cell, delay_svg, heatmap_svg


def parse(svg: str) -> None:
    ElementTree.fromstring(svg)  # noqa: S314 (our own output, not untrusted input)


D1, D2, D3 = date(2026, 8, 3), date(2026, 8, 4), date(2026, 8, 5)


def test_heatmap_is_valid_svg_and_never_draws_an_unproven_day_as_a_zero() -> None:
    patients = {
        "p1-aaaaaaaa": {
            D1: Cell("confirmed", 2, 2),
            D2: Cell("confirmed", 0, 2),  # a proven zero
            D3: Cell("provisional", 0, 2),  # not proven: must not look like the zero
        }
    }
    svg = heatmap_svg(patients, D1, D3)
    parse(svg)
    assert svg.count("fill='#f0a030'") == 2  # one cell and the legend swatch, not two cells
    assert "url(#unproven)" in svg
    assert NOT_MEDICAL in svg


def test_heatmap_puts_the_patient_who_took_most_doses_on_top() -> None:
    patients = {
        "low-aaaaaaaa": {D1: Cell("confirmed", 0, 2)},
        "high-bbbbbbb": {D1: Cell("confirmed", 2, 2)},
    }
    svg = heatmap_svg(patients, D1, D1)
    assert svg.index("high-bbb") < svg.index("low-aaaa")


def test_delay_curve_is_valid_svg_with_negative_delays_and_empty_input() -> None:
    parse(delay_svg([-30.0, 3600.0, 86400.0 * 5, 86400.0 * 20]))
    parse(delay_svg([]))
    assert NOT_MEDICAL in delay_svg([60.0])
