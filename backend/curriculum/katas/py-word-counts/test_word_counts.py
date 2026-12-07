from word_counts import build_vocab, encode, tokenize, top_words

TEXT = "The cat sat. The cat ran! A dog sat, the end. 42 cats?"


def test_tokenize_lowercases_and_splits_on_non_letters():
    assert tokenize("Hello, hello world!") == ["hello", "hello", "world"]
    assert tokenize("GPT-4o costs $5") == ["gpt", "o", "costs"]
    assert tokenize("") == []


def test_top_words_orders_by_count_then_alphabetically():
    assert top_words(TEXT, 3) == [("the", 3), ("cat", 2), ("sat", 2)]


def test_top_words_ignores_stopwords():
    assert top_words(TEXT, 2, stopwords=frozenset({"the", "a"})) == [("cat", 2), ("sat", 2)]


def test_top_words_with_k_larger_than_vocabulary():
    assert top_words("b a b", 10) == [("b", 2), ("a", 1)]


def test_build_vocab_uses_first_appearance_order_from_one():
    vocab = build_vocab(["b a b", "c A"])
    assert vocab == {"b": 1, "a": 2, "c": 3}


def test_encode_maps_unknown_words_to_zero():
    vocab = build_vocab(["the cat sat"])
    assert encode("The dog sat", vocab) == [1, 0, 3]
