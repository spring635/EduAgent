from app.schemas.personalized_rag import RagWrongItemsStorage
from app.services.wrong_item_storage_adapter import read_wrong_items, wrong_items_or_empty


def _wrong_item() -> dict[str, object]:
    return {
        "item_id": 7,
        "question": "检索阶段的目标是什么？",
        "answer": "不知道",
        "correct_answer": "从知识库中找回相关片段。",
        "knowledge_tags": ["retrieval"],
    }


def test_wrong_item_adapter_accepts_only_versioned_phase4_object_or_legacy_list():
    phase4 = RagWrongItemsStorage(items=[_wrong_item()]).model_dump(mode="json")
    phase4_storage = read_wrong_items(phase4)
    legacy_storage = read_wrong_items([_wrong_item()])

    assert phase4_storage is not None
    assert phase4_storage.storage_kind == "phase4"
    assert phase4_storage.is_phase4 is True
    assert phase4_storage.items[0]["item_id"] == 7
    assert legacy_storage is not None
    assert legacy_storage.storage_kind == "legacy"
    assert legacy_storage.is_phase4 is False


def test_wrong_item_adapter_fails_closed_for_unversioned_or_mixed_payloads():
    valid_item = _wrong_item()
    malformed_phase4 = {
        "contract_version": "phase4.rag.v1",
        "items": [{**valid_item, "knowledge_tags": []}],
    }
    mixed_list = [{**valid_item, "contract_version": "phase4.rag.v1"}]

    for raw in (
        None,
        {"items": [valid_item]},
        {"contract_version": "phase4.rag.v1"},
        malformed_phase4,
        mixed_list,
        [valid_item, "not-an-item"],
    ):
        assert read_wrong_items(raw) is None
        assert wrong_items_or_empty(raw) == []
