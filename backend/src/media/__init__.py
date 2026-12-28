"""Transcription, timeline, captions, reframing, and ffmpeg building blocks."""

import os

# Read by OpenCV when it is first loaded, so it stands before every ``import cv2`` of this package. By itself OpenCV starts a thread per
# processor, and for pictures this small they mostly wait for each other: finding the text in one frame costs 1.2 seconds of processor
# time on 32 threads, 0.4 on 12 and 0.15 on two, with the same boxes.
os.environ.setdefault("OPENCV_FOR_THREADS_NUM", "2")
# The same for the matrix library of numpy: a thread per processor, which spin while they wait. The matrices here are small.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
