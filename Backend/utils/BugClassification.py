import asyncio
import json
import re
import traceback
from typing import Literal

from pydantic import BaseModel, Field


# --------------------------------------------------
# 1. PYDANTIC SCHEMAS
# --------------------------------------------------

class BugClassification(BaseModel):

    bug_index: int = Field(
        description="Index of the original bug in the input list"
    )

    severity: Literal[
        "critical", "high", "medium", "low"
    ]

    priority: Literal[
        "P0", "P1", "P2", "P3"
    ]

    impact: str = Field(
        description="What impact this bug can have on the application"
    )

    reasoning: str = Field(
        description="Why this severity and priority were assigned"
    )


class BugClassificationResult(BaseModel):

    classifications: list[BugClassification]