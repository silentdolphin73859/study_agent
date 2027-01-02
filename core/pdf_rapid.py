"""Bounded ONNX sessions for the local PDF worker."""

from threading import Lock

_INIT_LOCK = Lock()


def rapid_reader(*, detect=None):
    from rapidocr_onnxruntime import RapidOCR, utils

    # RapidOCR 1.2.3 constructs ONNX sessions without a thread limit.
    # Serialize the temporary override when several PDFs are ingested together.
    with _INIT_LOCK:
        session_options = utils.SessionOptions

        def bounded_options():
            options = session_options()
            options.intra_op_num_threads = 2
            options.inter_op_num_threads = 1
            return options

        utils.SessionOptions = bounded_options
        try:
            # For the default reader match extract._get_ocr() exactly. The
            # table and margin readers still opt into their original tuning.
            if detect is None:
                return RapidOCR()
            return RapidOCR(use_angle_cls=False, use_text_det=detect, text_score=0.35,
                            width_height_ratio=-1)
        finally:
            utils.SessionOptions = session_options
