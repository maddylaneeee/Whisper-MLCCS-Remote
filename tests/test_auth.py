from whisper_mlccs_remote.common.auth import append_key, generate_key, key_hash, load_key_hashes, normalize_key, verify_key_hash


def test_key_normalization_and_hash(tmp_path):
    key = normalize_key("abcde fghij klmno pqrst uvwxy")
    assert key == "ABCDE-FGHIJ-KLMNO-PQRST-UVWXY"
    path = tmp_path / "keys.txt"
    append_key(path, key)
    hashes = load_key_hashes(path)
    assert verify_key_hash(key_hash(key), hashes)
    assert not verify_key_hash("0" * 64, hashes)


def test_generate_key_shape():
    key = generate_key()
    assert len(key) == 29
    assert key.count("-") == 4

