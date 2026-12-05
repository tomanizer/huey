"""Tests for shared backend utilities."""

import math

from server.utils import json_safe_value


def test_json_safe_value_replaces_non_finite_floats() -> None:
    assert json_safe_value(float("nan")) is None
    assert json_safe_value(float("inf")) is None
    assert json_safe_value(float("-inf")) is None


def test_json_safe_value_keeps_finite_and_non_float_values() -> None:
    assert json_safe_value(1.5) == 1.5
    assert json_safe_value(0) == 0
    assert json_safe_value("NaN") == "NaN"
    assert json_safe_value(None) is None
    assert math.isclose(json_safe_value(-2.25), -2.25)


def test_json_safe_value_walks_nested_containers() -> None:
    value = {"a": [1.0, float("nan")], "b": (float("inf"), "x"), "c": {"d": float("-inf")}}
    assert json_safe_value(value) == {"a": [1.0, None], "b": [None, "x"], "c": {"d": None}}
