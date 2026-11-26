from pathlib import Path

from murph.memory.history import ConversationStore


def test_guardar_listar_y_retomar(tmp_path: Path):
    store = ConversationStore(tmp_path)
    messages = [
        {"role": "user", "content": "hola"},
        {"role": "assistant", "content": "qué hay"},
    ]

    path = store.save("charla uno", messages)

    assert path.exists()
    assert store.exists("charla uno")
    assert store.load("charla uno") == messages
    items = store.list()
    assert len(items) == 1
    assert items[0]["name"] == "charla uno"
    assert items[0]["messages"] == 2
    assert items[0]["preview"] == "hola"
    assert store.latest() == "charla uno"


def test_borrar_y_sugerir_nombre(tmp_path: Path):
    store = ConversationStore(tmp_path)
    store.save("temporal", [{"role": "user", "content": "x"}])

    assert store.delete("temporal") is True
    assert store.delete("temporal") is False
    assert store.list() == []
    assert store.suggest_name().startswith("charla-")
