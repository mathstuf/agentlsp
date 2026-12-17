from agentlsp.questions import question_at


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
