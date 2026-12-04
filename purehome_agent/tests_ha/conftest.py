"""Fixtures: copia ../integracao/walter para custom_components/walter (pasta ignorada pelo git) e libera integrações custom."""
import shutil
from pathlib import Path

import pytest

_AQUI = Path(__file__).parent
_DESTINO = _AQUI / "custom_components" / "walter"
shutil.rmtree(_DESTINO, ignore_errors=True)
shutil.copytree(_AQUI.parent / "integracao" / "walter", _DESTINO, ignore=shutil.ignore_patterns("__pycache__"))

# o plugin traz o próprio pacote custom_components (testing_config); acrescenta o nosso ao caminho dele
import custom_components  # noqa: E402

if str(_DESTINO.parent) not in custom_components.__path__:
    custom_components.__path__.append(str(_DESTINO.parent))


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield
