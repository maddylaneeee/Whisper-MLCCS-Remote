from whisper_mlccs_remote.client.app import format_key_for_display


def test_format_key_for_display_uppercases_and_inserts_separators():
    assert format_key_for_display("abcde-fghij klmno.pqrst_uvwxyzzz") == "ABCDE-FGHIJ-KLMNO-PQRST-UVWXY"
