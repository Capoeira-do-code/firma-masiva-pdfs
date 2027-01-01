"""Al actualizar una plantilla se conserva su archivo, incluso sin letras latinas."""

import pytest

from stamper.core.models import Template, TextElement
from stamper.services.jsonstore import write_json
from stamper.services.template_manager import TemplateManager


@pytest.mark.parametrize("legacy", [False, True], ids=["nueva", "nombre-aleatorio-antiguo"])
def test_update_armenian_template_in_place(tmp_path, legacy):
    manager = TemplateManager(tmp_path)
    original = Template(name="Ստորագրություն", created_at="2025-01-05T10:00:00")
    if legacy:
        path = tmp_path / "plantilla-a1b2c3.json"
        assert write_json(path, original.to_dict())
    else:
        path = manager.path_for(original.name)
        assert manager.save(original).path == path

    reopened = TemplateManager(tmp_path)
    updated = reopened.save(Template(name=original.name, elements=[TextElement(text="Նոր")]))
    assert updated.path == path == reopened.path_for(original.name)
    assert list(tmp_path.glob("*.json")) == [path]
    assert reopened.names() == [original.name]
    saved = reopened.get(original.name)
    assert saved.created_at == original.created_at
    assert saved.elements[0].text == "Նոր"
