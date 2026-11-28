import uuid
from State.state import CodeOpsState


def job_create_node(state:CodeOpsState):
  job_id = str(uuid.uuid4())
  return{
      "job_id":job_id,
      "current_status":'started',
      "errors": []
  }