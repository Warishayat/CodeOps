from pydantic import BaseModel, Field


class RepositoryAnalysis(BaseModel):
    overview: str = Field(
        description="Overall purpose and functionality of the repository"
    )
    architecture: str = Field(
        description="Repository architecture and design"
    )
    components: list[str] = Field(
        description="Important components and their responsibilities"
    )
    technologies: list[str] = Field(
        description="Technologies and how they are used"
    )
    code_quality: str = Field(
        description="Code organization, maintainability and quality observations"
    )
    security_observations: list[str] = Field(
        description="Potential security observations based on inspected code"
    )
    recommendations: list[str] = Field(
        description="Suggestions for improving the repository"
    )