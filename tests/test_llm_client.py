"""Testes do llm_client: normalizacao, fuzzy, validacao e retry. Sem rede, sem API key."""

import json

import pytest

import llm_client


# ---------- normalizacao ----------

def test_normalize_item():
    assert llm_client.normalize_item("kf40977") == "KF40977"
    assert llm_client.normalize_item(" KR-00603 ") == "KR00603"
    assert llm_client.normalize_item("kr006o3") == "KR00603"  # O -> 0
    assert llm_client.normalize_item("") == ""


def test_normalize_box():
    assert llm_client.normalize_box("myr4300033a") == "MYR4300033A"
    assert llm_client.normalize_box("100081478O") == "1000814780"
    assert llm_client.normalize_box(None) is None


# ---------- fuzzy ----------

def test_fuzzy_exact():
    assert llm_client.fuzzy_item("KF40977") == ("KF40977", "exact")


def test_fuzzy_one_char():
    code, status = llm_client.fuzzy_item("KF40978")
    assert code == "KF40977"
    assert status.startswith("fuzzy")


def test_fuzzy_keeps_kr_variants_distinct():
    # KR00603 e KR060603 sao pecas distintas (catalogo v1.5); tamanhos
    # diferentes impedem correcao de uma para a outra.
    assert llm_client.fuzzy_item("KR00603")[1] == "exact"
    assert llm_client.fuzzy_item("KR060603")[1] == "exact"


def test_fuzzy_unknown():
    code, status = llm_client.fuzzy_item("ZZ99999")
    assert code == "ZZ99999"
    assert status == "not_in_catalog"


# ---------- box ----------

@pytest.mark.parametrize("box", ["MYR4300033A", "MYS4450072D", "1000575323", "RJ5222039", None])
def test_validate_box_ok(box):
    assert llm_client.validate_box(box)[0] is True


@pytest.mark.parametrize("box", ["WG123456", "SZ999", "XXX000"])
def test_validate_box_rejected(box):
    assert llm_client.validate_box(box)[0] is False


# ---------- quantidade ----------

@pytest.mark.parametrize(
    "qty,item",
    [(24, "KF40977"), (108, "KR06881200"), (1, "9F33301"), (20, "KA76196050")],
)
def test_validate_quantity_default(qty, item):
    assert llm_client.validate_quantity(qty, item)[0] is True


def test_validate_quantity_gasket_100_ok():
    # Regressao: XP05783 usa QTY 100 via PO e era reprovada pela whitelist global.
    assert llm_client.validate_quantity(100, "XP05783")[0] is True


def test_validate_quantity_100_rejected_for_other_items():
    assert llm_client.validate_quantity(100, "KF40977")[0] is False


@pytest.mark.parametrize(
    "qty,item",
    [(40, "KA4568"), (106, "KA57089175"), (None, "KF40977")],
)
def test_validate_quantity_rejected(qty, item):
    assert llm_client.validate_quantity(qty, item)[0] is False


# ---------- process() com LLM mockado ----------

def _fake_extract(data):
    def _extract(ocr_text, client=None):
        return dict(data), json.dumps(data)
    return _extract


def test_process_ok(monkeypatch):
    monkeypatch.setattr(
        llm_client, "extract_with_llm",
        _fake_extract({"item_number": "KF40977", "box_number": "MYR4300033A", "quantity": 24}),
    )
    r = llm_client.process("ocr qualquer")
    assert r["status"] == "OK"
    assert r["item_number"] == "KF40977"
    assert r["box_number"] == "MYR4300033A"
    assert r["quantity"] == 24
    assert r["qty_status"] == "qty-ok"


def test_process_gasket_ok(monkeypatch):
    monkeypatch.setattr(
        llm_client, "extract_with_llm",
        _fake_extract({"item_number": "XP05783", "box_number": None, "quantity": 100}),
    )
    r = llm_client.process("ocr qualquer")
    assert r["status"] == "OK"


def test_process_review_qty(monkeypatch):
    monkeypatch.setattr(
        llm_client, "extract_with_llm",
        _fake_extract({"item_number": "KA4568", "box_number": None, "quantity": 40}),
    )
    r = llm_client.process("ocr qualquer")
    assert r["status"] == "REVIEW QTY"
    assert any("Suspicious Qty 40" in w for w in r["warnings"])


def test_process_review_bad_box(monkeypatch):
    monkeypatch.setattr(
        llm_client, "extract_with_llm",
        _fake_extract({"item_number": "KF40977", "box_number": "WG123", "quantity": 24}),
    )
    r = llm_client.process("ocr qualquer")
    assert r["status"] == "REVIEW"


# ---------- retry / formato ----------

class _Msg:
    def __init__(self, content):
        self.content = content


class _Choice:
    def __init__(self, content):
        self.message = _Msg(content)


class _Resp:
    def __init__(self, content):
        self.choices = [_Choice(content)]


class _FailThenOk:
    """Falha N vezes e depois retorna JSON valido. Registra os kwargs recebidos."""

    def __init__(self, fails):
        self.fails = fails
        self.calls = 0
        self.kwargs = None
        self.chat = self
        self.completions = self

    def create(self, **kwargs):
        self.calls += 1
        self.kwargs = kwargs
        if self.calls <= self.fails:
            raise ConnectionError("boom")
        return _Resp('{"item_number":"KF40977","box_number":null,"quantity":24}')


def test_extract_retries_then_succeeds(monkeypatch):
    monkeypatch.setattr(llm_client.time, "sleep", lambda s: None)
    client = _FailThenOk(fails=2)
    data, _ = llm_client.extract_with_llm("ocr", client=client)
    assert data["item_number"] == "KF40977"
    assert client.calls == 3


def test_extract_asks_for_json_object(monkeypatch):
    monkeypatch.setattr(llm_client.time, "sleep", lambda s: None)
    client = _FailThenOk(fails=0)
    llm_client.extract_with_llm("ocr", client=client)
    assert client.kwargs["response_format"] == {"type": "json_object"}


def test_extract_gives_up(monkeypatch):
    monkeypatch.setattr(llm_client.time, "sleep", lambda s: None)
    monkeypatch.setattr(llm_client, "LLM_MAX_RETRIES", 2)
    client = _FailThenOk(fails=99)
    with pytest.raises(RuntimeError, match="2 tentativas"):
        llm_client.extract_with_llm("ocr", client=client)
    assert client.calls == 2
