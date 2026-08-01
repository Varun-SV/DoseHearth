from __future__ import annotations

import logging
import os
import time


def main() -> None:
    logging.basicConfig(level=os.getenv("DOSEHEARTH_LOG_LEVEL", "INFO"))
    logger = logging.getLogger("dosehearth.ai-worker")
    device = os.getenv("DOSEHEARTH_AI_DEVICE", "cpu")
    logger.warning(
        "AI worker foundation started on %s; model adapters and the reviewed-draft queue "
        "must be implemented before document processing is enabled.",
        device,
    )
    while True:
        time.sleep(60)


if __name__ == "__main__":
    main()
