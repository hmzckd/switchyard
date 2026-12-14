from pydantic import BaseModel


class Stats(BaseModel):
    chat_requests: int = 0
    embedding_requests: int = 0
    rejected_requests: int = 0
    tokens_generated: int = 0
    streams_started: int = 0
    streams_completed: int = 0
    streams_cancelled: int = 0
    streams_cut: int = 0
