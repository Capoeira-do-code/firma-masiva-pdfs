"""Verifica los catálogos sin depender del idioma del equipo."""

import json
from pathlib import Path
import re
from string import Formatter

import pytest

from stamper.languages import LANGUAGES
from stamper.ui import i18n
from stamper.ui.translations import TRANSLATIONS


def _fields(text):
    return sorted((name, spec, conv) for _, name, spec, conv in Formatter().parse(text)
                  if name is not None)


def _controls(text):
    return re.findall(r"Ctrl\+[\w+\-]+|\(\*[^)]*\)|;;", text)


@pytest.mark.parametrize("code", sorted(set(LANGUAGES) - {"es"}))
def test_locale_preserves_values_shortcuts_and_filters(code):
    translated = i18n.catalog(code)
    if code not in {"en", "pt"}:
        path = Path(i18n.__file__).with_name("locales") / f"{code}.json"
        assert json.loads(path.read_text(encoding="utf-8")) == translated
    assert translated.keys() == TRANSLATIONS.keys()
    for source, text in translated.items():
        assert text.strip() and "<unk>" not in text, source
        assert _fields(text) == _fields(source), source
        assert _controls(text) == _controls(TRANSLATIONS[source][0]), source
