"""Start the independent read-only Fusion Atlas data API."""
import os

import uvicorn


if __name__ == "__main__":
    uvicorn.run(
        "data_api.app:app",
        host="127.0.0.1",
        port=int(os.getenv("DATA_API_PORT", "18100")),
        log_level=os.getenv("DATA_API_LOG_LEVEL", "info"),
    )
