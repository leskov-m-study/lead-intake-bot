class SpeechRecognitionUnavailable(RuntimeError):
    """The transcription provider could not process the request."""

    pass


class SpeechRecognitionRejected(RuntimeError):
    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)
