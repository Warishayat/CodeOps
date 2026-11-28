from pydantic import BaseModel, Field
from typing import Literal


class DetectedBug(BaseModel):

    file_path: str = Field(
        description="Path of the file containing the issue"
    )

    line_number: int | None = Field(
        default=None,
        description="Approximate line number where the issue occurs"
    )

    title: str = Field(
        description="Short title of the identified bug"
    )

    description: str = Field(
        description="Detailed explanation of the bug"
    )

    severity: Literal[
        "critical", "high", "medium", "low"
    ] = Field(
        description="Severity of the identified bug"
    )

    evidence: str = Field(
        description="Relevant source code proving the issue"
    )

    recommendation: str = Field(
        description="Suggested approach to fix the issue"
    )


class BugDetectionResult(BaseModel):

    bugs: list[DetectedBug] = Field(
        description="List of verified potential bugs found in the repository"
    )