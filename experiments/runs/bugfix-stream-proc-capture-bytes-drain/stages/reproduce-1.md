packages/stream-proc/tests/test_capture_bytes.py::test_child_that_exits_is_not_held_by_a_background_pipe_holder
packages/stream-proc/tests/test_capture_bytes.py::test_drain_bounds_the_wait_for_a_holder_of_stderr
packages/stream-proc/tests/test_capture_bytes.py::test_stdin_none_inherits_the_callers_stdin
packages/stream-proc/tests/test_capture_bytes.py::test_stdin_takes_a_file_object
packages/stream-proc/tests/test_capture_bytes.py::test_stdin_takes_a_file_descriptor
packages/stream-proc/tests/test_capture_bytes.py::test_input_together_with_a_non_default_stdin_is_a_value_error
Wrote 7 tests in test_capture_bytes.py; 6 red (pipe holder stdout/stderr, stdin None/file/fd, ValueError); large-input-early-exit test already passed so not listed. Red: assert (124, True, b'hi\n') == (0, False, b'hi\n')
