"""Offline replay of selected persisted turns; prints counts only, never source text."""
import json
import sys
from pathlib import Path

import backend.tests  # Install test isolation before application imports.
from app.services import source_qa_service as qa
from app.services.source_qa_contract import SUPPLEMENT_INPUT_POLICY, validate_frozen


TURN_IDS = (
    "chat_turn_5becdb86feaccfe5e5f1a7479751317b88590e01cd9a494f",
    "chat_turn_1b15eb4a5e15a5b9623b6bf17bf28fee962827c367418dfc",
    "chat_turn_a05f85acced8133f6a258ebf80feeba2f7523c153f960451",
)
FEEDBACK = {"instruction": "补查已结束；用现有证据回答并明确剩余缺口，不再请求补查。"}


def replay(path):
    rows = {row["turn_id"]: row for row in json.loads(Path(path).read_text())["rows"]
            if row["turn_id"] in TURN_IDS}
    assert set(rows) == set(TURN_IDS)
    for turn_id in TURN_IDS:
        row = rows[turn_id]
        frozen = row["frozen"]
        validate_frozen(frozen)
        execution = row["execution"]
        assert execution["result"]["error"] == "ValueError:source_qa_input_capacity_exceeded"
        first = execution["attempts"][0]
        initial_count = len(json.loads(first["messages"][1]["content"])["sources"])
        originals = dict(list(execution["sources"].items())[:initial_count])
        new_units = list(execution["sources"].values())[initial_count:]
        assert list(originals) == [f"S{i}" for i in range(1, initial_count + 1)]
        assert len(new_units) == 8
        # The persisted hash remains the issuance identity during this counterfactual
        # replay. Only the new admission switch changes; no turn is rewritten.
        replay_frozen = {**frozen, "supplement_input_policy": SUPPLEMENT_INPUT_POLICY}
        full_bytes = qa.generation_messages(replay_frozen, execution["sources"],
            execution["traces"], FEEDBACK, False)[1]
        admitted = dict(originals)
        count = qa.admit_supplement(replay_frozen, admitted, new_units,
            execution["traces"], FEEDBACK)
        messages, next_bytes = qa.generation_messages(replay_frozen, admitted,
            execution["traces"], FEEDBACK, False)
        assert list(admitted.items())[:initial_count] == list(originals.items())
        assert count == len(admitted) - initial_count
        assert next_bytes <= frozen["max_input_bytes"]
        original_messages, original_bytes = qa.generation_messages(frozen, originals,
            execution["traces"][:1], None,
            json.loads(first["messages"][1]["content"])["can_lookup"])
        assert original_messages[0] == first["messages"][0]
        assert json.loads(original_messages[1]["content"]) == json.loads(first["messages"][1]["content"])
        assert original_bytes == first["input_bytes"]
        assert len(json.dumps(messages, ensure_ascii=False).encode()) == next_bytes
        print(json.dumps({"turn_id": turn_id, "first_input_bytes": first["input_bytes"],
            "all_new_input_bytes": full_bytes, "over_limit_bytes": full_bytes - frozen["max_input_bytes"],
            "new_source_count": count, "next_input_bytes": next_bytes,
            "max_input_bytes": frozen["max_input_bytes"],
            "old_source_count": initial_count}, ensure_ascii=False))


if __name__ == "__main__":
    replay(sys.argv[1])
