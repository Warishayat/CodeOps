from pathlib import Path
from langchain_groq import ChatGroq
from dotenv import load_dotenv
import os
from utils.RepoAnalysis import RepositoryAnalysis
from utils.BugClassification import BugClassificationResult


load_dotenv(Path(__file__).resolve().parent.parent / ".env")

GROQ_API_KEY = os.getenv('GROQ_API_KEY')
if not GROQ_API_KEY:
    raise ValueError("GROQ_API_KEY environment variable is not set.")
os.environ['GROQ_API_KEY'] = GROQ_API_KEY

Model = ChatGroq(
    model="openai/gpt-oss-20b",
    temperature=0,
    max_tokens=8192,
    reasoning_effort="low"
)

Analysis_Model = Model.with_structured_output(schema=RepositoryAnalysis)
import json

Bug_Analysis_Model = Model.bind(
    response_format={
        "type": "json_object"
    }
)

Bug_Classification_Model = Model.with_structured_output(
    BugClassificationResult,
    method="json_mode",
)


if __name__ == "__main__":
    res = Model.invoke("who is waris hayat abbasi?")