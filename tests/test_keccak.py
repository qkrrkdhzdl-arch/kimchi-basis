import pytest

from basis.keccak import keccak256, selector

VECTORS = [
    (b"", "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"),
    (b"abc", "4e03657aea45a94fc7d47ba826c8d667c0d1e6e33a64a036ec44f58fa12d6c45"),
    (b"transfer(address,uint256)", "a9059cbb2ab09eb219583f4a59a5d0623ade346d962bcd4e46b11da047c9049b"),
    (b"A" * 136, "cfbaa33d0639debd26f425287642acd461b3064b2bae139ea5919adba46f40f1"),
    (b"kimchi-basis", "5d77d2393baf878511208859538cd731594f254d2a0574f841057fcf8f0e7e1a"),
]


@pytest.mark.parametrize("data,expected", VECTORS)
def test_keccak_vectors(data, expected):
    assert keccak256(data).hex() == expected


def test_selectors_match_published_values():
    assert selector("getPool(address,address,uint24)").hex() == "1698ee82"
    assert selector("slot0()").hex() == "3850c7bd"
    assert selector("liquidity()").hex() == "1a686502"
    assert selector(
        "quoteExactInputSingle((address,address,uint256,uint24,uint160))"
    ).hex() == "c6a5026a"
    assert selector(
        "exactInputSingle((address,address,uint24,address,uint256,uint256,uint160))"
    ).hex() == "04e45aaf"
