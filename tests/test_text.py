from faxmesh.text import clean


def test_transliterates_and_collapses():
    raw = "Café  “meeting”— at  9\r\n\r\n\r\n\r\nStraße\t1"
    assert clean(raw) == 'Cafe "meeting"- at 9\n\nStrasse 1'


def test_drops_unmappable_characters():
    assert clean("ok ☃ \U0001f600 done") == "ok done"
