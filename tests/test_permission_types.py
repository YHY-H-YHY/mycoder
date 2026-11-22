from mycoder.permission import Choice, Decision, Mode, Source, Verdict, parse_mode


def test_mode_cycle_returns_to_default():
    seen = [Mode.DEFAULT]
    for _ in range(4):
        seen.append(seen[-1].next())
    assert seen == [Mode.DEFAULT, Mode.ACCEPT_EDITS, Mode.PLAN, Mode.BYPASS, Mode.DEFAULT]


def test_mode_labels():
    assert [m.label for m in Mode] == ["DEFAULT", "ACCEPT EDITS", "PLAN", "BYPASS"]


def test_parse_mode():
    assert parse_mode("ACCEPTEDITS") is Mode.ACCEPT_EDITS
    assert parse_mode(" bypassPermissions ") is Mode.BYPASS
    assert parse_mode("plan") is Mode.PLAN
    assert parse_mode("x") is None
    assert parse_mode(3) is None
    assert parse_mode(None) is None


def test_choices_for_ask_rule_and_mode():
    by_rule = Verdict(Decision.ASK, Source.RULE, "命中 ask 规则 Read(.env)", "Read(.env)")
    by_mode = Verdict(Decision.ASK, Source.MODE, "default 模式下命令执行需要确认")
    assert by_rule.choices == (Choice.ALLOW_ONCE, Choice.DENY)
    assert by_mode.choices == (Choice.ALLOW_ONCE, Choice.ALLOW_SESSION, Choice.ALLOW_ALWAYS,
                               Choice.DENY)
