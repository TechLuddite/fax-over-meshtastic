import pytest

from faxmesh.addressing import (AddressError, dial_to_node_id, dial_to_node_num,
                                node_id_to_num, node_num_to_dial, node_num_to_id)


def test_design_doc_example_round_trips():
    num = node_id_to_num("!a1b2c3d4")
    assert num == 0xA1B2C3D4
    dial = node_num_to_dial(num)
    assert dial == "2712847316"
    assert dial_to_node_id(dial) == "!a1b2c3d4"


def test_small_numbers_are_zero_padded():
    assert node_num_to_dial(0x10) == "0000000016"
    assert node_num_to_id(dial_to_node_num("0000000016")) == "!00000010"


def test_largest_unicast_node():
    assert dial_to_node_num("4294967294") == 0xFFFFFFFE


@pytest.mark.parametrize("digits", [
    "123",              # too short
    "12345678901",      # too long
    "42949672a5",       # not digits
    "4294967296",       # over 32 bits
    "4294967295",       # broadcast
    "0000000000",       # node 0
    "١٢٣٤٥٦٧٨٩٠",       # non-ASCII digits pass str.isdigit
])
def test_bad_dial_strings(digits):
    with pytest.raises(AddressError):
        dial_to_node_num(digits)


@pytest.mark.parametrize("node_id", ["a1b2c3d4", "!a1b2c3", "!a1b2c3d4e", "!g1b2c3d4"])
def test_bad_node_ids(node_id):
    with pytest.raises(AddressError):
        node_id_to_num(node_id)
