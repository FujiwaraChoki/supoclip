"""Failures caused by the file the user submitted.

These are not outages. Workers must not retry them, and they must not be
reported as tracked exceptions: a video-only upload used to surface later as
``No audio stream`` from the same ``Exception`` site as AssemblyAI 5xx
transcription errors, so the two shared one PostHog fingerprint and paged
on-call.
"""


NO_AUDIO_ERROR_CODE = "no_audio"
VIDEO_NO_AUDIO = "VIDEO_NO_AUDIO"
NO_AUDIO_MESSAGE = (
    "This video has no audio track. SupoClip needs speech to find clips. "
    "Please upload a file with sound or paste the YouTube link instead. "
    "No minutes were used."
)
NO_USABLE_AUDIO_ERROR_CODE = "no_usable_audio"
NO_USABLE_AUDIO_MESSAGE = (
    "We couldn't use the audio in this video, so there was no speech to find "
    "clips in. Export it again with a standard audio track (for example AAC) "
    "and upload the new file. The minutes for this video were refunded."
)


class UserInputError(Exception):
    """A problem with the user's media. Not retried and not tracked as a crash."""

    retryable = False
    error_code = "user_input"

    @property
    def fingerprint(self) -> str:
        """Stable PostHog grouping key, distinct from provider transcription errors."""
        return f"user-input:{self.error_code}"


class MissingAudioError(UserInputError):
    """The upload has a picture and no audio stream."""

    error_code = NO_AUDIO_ERROR_CODE

    def __init__(self) -> None:
        super().__init__(NO_AUDIO_MESSAGE)


class UnusableAudioError(UserInputError):
    """The file has audio ffmpeg could not turn into something to transcribe.

    Sending the original file to the provider instead only fails there, often
    as "No audio stream", after a paid upload.
    """

    error_code = NO_USABLE_AUDIO_ERROR_CODE

    def __init__(self) -> None:
        super().__init__(NO_USABLE_AUDIO_MESSAGE)


# A resume would charge the same file again and fail the same way.
UNRETRYABLE_AUDIO_ERRORS = {
    NO_AUDIO_ERROR_CODE: NO_AUDIO_MESSAGE,
    NO_USABLE_AUDIO_ERROR_CODE: NO_USABLE_AUDIO_MESSAGE,
}


class UnreadableAudioTracksError(UnusableAudioError):
    """Several audio tracks, and none could be decoded even with a tolerant decode."""

    def __init__(self) -> None:
        UserInputError.__init__(
            self,
            "We couldn't read the audio in this video. It has several audio tracks and none of "
            "them could be decoded. Export it again with a single audio track and try again. "
            "The minutes for this video were refunded.",
        )
