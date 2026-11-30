"""Finalize the media before starting any speech work."""


def finalize_recording(recorder, convert=None):
    try:
        source = recorder.stop()
    finally:
        recorder.close()
    if convert is not None:
        convert(source)
    return source
