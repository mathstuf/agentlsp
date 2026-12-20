import json

import pytest

from agentlsp.questions import ContextLimits, question_at


def test_prompt_bounds_context_on_both_sides_of_the_target():
    target = "call(" + "x" * 5_000 + ")"
    lines = ["x" * 5_000, "# agentlsp: explain this\n", target, "y" * 5_000]
    question = question_at(lines, 1)
    assert question is not None
    assert question.target_line == 2
    assert question.target == target
    prompt = question.prompt()
    assert "call(" in prompt
    assert "explain this" in prompt
    assert len(prompt) < 4_500


def test_marker_must_be_a_standalone_comment_above_code():
    assert question_at(["value = '# agentlsp: explain'\n", "call()\n"], 0) is None
    assert question_at(["# agentlsp: explain\n", "\n"], 0) is None
    assert question_at(["// agentlsp: explain\n", "call()\n"], 0) is not None


@pytest.mark.parametrize("line_limit", [1, 2, 6])
def test_context_line_budget_keeps_the_nearest_lines(line_limit):
    before = [f"before {line}\n" for line in range(6)]
    after = [f"after {line}\n" for line in range(6)]
    lines = [*before, "# agentlsp: explain\n", "call()\n", *after]
    question = question_at(lines, 6, ContextLimits(lines=line_limit))
    assert question is not None
    assert question.before == "".join(before[-line_limit:])
    assert question.after == "".join(after[:line_limit])


def test_context_character_budget_clips_nearest_text_on_each_side():
    lines = ["prefix 🦆é\n", "# agentlsp: explain\n", "call()\n", "🦆é suffix\n"]
    question = question_at(lines, 1, ContextLimits(chars=3))
    assert question is not None
    assert question.before == "🦆é\n"
    assert question.after == "🦆é "
    context = json.loads(question.prompt().split("\n", 1)[1])
    assert context == {
        "question": "explain",
        "preceding_code": "🦆é\n",
        "target_line": "call()",
        "following_code": "🦆é ",
    }


@pytest.mark.parametrize(
    "limits",
    [ContextLimits(lines=0), ContextLimits(chars=0), ContextLimits(lines=0, chars=0)],
)
def test_zero_context_budgets_do_not_remove_the_target(limits):
    lines = ["before\n", "# agentlsp: explain\n", "call()\n", "after\n"]
    question = question_at(lines, 1, limits)
    assert question is not None
    assert question.before == question.after == ""
    assert question.target == "call()"


def test_context_budgets_can_exceed_the_defaults_without_changing_them():
    lines = ["x" * 2_000, "# agentlsp: explain\n", "call()\n", "y" * 2_000]
    configured = question_at(lines, 1, ContextLimits(chars=1_800))
    default = question_at(lines, 1)
    assert configured is not None and default is not None
    assert configured.before == "x" * 1_800
    assert configured.after == "y" * 1_800
    assert default.before == "x" * 1_200
    assert default.after == "y" * 1_200
