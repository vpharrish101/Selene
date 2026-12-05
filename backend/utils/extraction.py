
from backend.utils.logging import setup_logging,get_logger
from backend.utils.pydantic_models import DocType,UnifiedDocument,EmailDoc,DocumentDoc,MeetingDoc,TicketDoc,TextChunk,CalendarDoc
from uuid import NAMESPACE_URL, uuid5
from typing import List
from langchain_text_splitters import RecursiveCharacterTextSplitter

setup_logging()
logger=get_logger(__name__,service="extraction")
splitter=RecursiveCharacterTextSplitter(chunk_size=500,chunk_overlap=50)

def type_detn(Data:dict)->DocType:
    """
    Takes in a dict and returns it's document type, implicitly.
    """
    keys=set(k.lower() for k in Data.keys())
    if "attendees" in keys and "start_time" in keys:
        return DocType.CALENDAR
    if "sender" in keys or "recipients" in keys or "thread_id" in keys:
        return DocType.EMAIL
    if "ticket_id" in keys or ("assignee" in keys and "reporter" in keys):
        return DocType.TICKET
    if "participants" in keys or ("action_items" in keys and "decisions" in keys):
        return DocType.MEETING
    if "title" in keys or "body" in keys or "author" in keys:
        return DocType.DOCUMENT
    
    return DocType.UNKNOWN


def normalize(data:dict,doc_type:DocType)->UnifiedDocument:

    if doc_type==DocType.EMAIL:
        email=EmailDoc(**data)
        return UnifiedDocument(
            doc_type=doc_type,
            title=email.subject,
            author=email.sender,
            timestamp=email.timestamp,
            body=f"From: {email.sender}\nTo: {', '.join(email.recipients)}\n"
                 f"CC: {', '.join(email.cc)}\nSubject: {email.subject}\n\n{email.body}",
            metadata={
                "sender": email.sender,
                "recipients": email.recipients,
                "cc": email.cc,
                "thread_id": email.thread_id,
                "attachments": email.attachments,},
        )
    
    elif doc_type==DocType.MEETING:
        meet=MeetingDoc(**data)
        body_parts=[meet.body or ""]
        if meet.decisions:
            body_parts.append("Decisions: "+"; ".join(meet.decisions))
        if meet.action_items:
            body_parts.append("Action Items: "+"; ".join(meet.action_items))
        if meet.follow_ups:
            body_parts.append("Follow-ups: "+"; ".join(meet.follow_ups))
        return UnifiedDocument(
            doc_type=doc_type,
            title=meet.title,
            body="\n".join(body_parts),
            metadata={
                "participants": meet.participants,
                "decisions": meet.decisions,
                "action_items": meet.action_items,
                "follow_ups": meet.follow_ups,
            },
        )
    
    elif doc_type == DocType.CALENDAR:
        event = CalendarDoc(**data)
        title = event.title or event.summary or "Calendar event"
        metadata = event.model_dump(include={"attendees", "organizer", "start_time", "end_time", "location"})
        fields = [title, f"Start: {event.start_time}"]
        if event.end_time:
            fields.append(f"End: {event.end_time}")
        if event.organizer:
            fields.append(f"Organizer: {event.organizer}")
        if event.attendees:
            fields.append("Attendees: " + ", ".join(event.attendees))
        if event.location:
            fields.append(f"Location: {event.location}")
        fields.append(event.body or event.description)
        return UnifiedDocument(doc_type=doc_type, title=title, author=event.organizer,
                               timestamp=event.start_time, metadata=metadata, body="\n".join(filter(None, fields)))

    elif doc_type==DocType.TICKET:
        ticket=TicketDoc(**data)
        return UnifiedDocument(
            doc_type=doc_type,
            title=ticket.summary or f"Ticket {ticket.ticket_id}",
            author=ticket.reporter,
            timestamp=ticket.created_at,
            body=f"Ticket: {ticket.ticket_id}\nReporter: {ticket.reporter}\n"
                 f"Assignee: {ticket.assignee}\nStatus: {ticket.status}\n"
                 f"Priority: {ticket.priority}\nDue: {ticket.due_at}\n\n"
                 f"{ticket.summary}\n{ticket.body}",
            metadata={
                "ticket_id": ticket.ticket_id,
                "reporter": ticket.reporter,
                "assignee": ticket.assignee,
                "status": ticket.status,
                "priority": ticket.priority,
                "due_at": ticket.due_at,
            },
        )
    
    else:
        doc=DocumentDoc(**{k:v for k,v in data.items() if k in DocumentDoc.model_fields})
        return UnifiedDocument(
            doc_type=doc_type if doc_type!=DocType.UNKNOWN else DocType.DOCUMENT,
            title=doc.title,
            author=doc.author,
            timestamp=doc.timestamp,
            body=doc.body,
            metadata={"source_path": doc.source_path},
        )
    

def chunk_text(doc: UnifiedDocument,doc_id:str)->List[TextChunk]:
    chunks=[]
    idx=0

    def add_chunks(text,extra_meta=None):
        nonlocal idx
        for part in splitter.split_text(text):
            chunks.append(
                TextChunk(
                    doc_id=doc_id,
                    text=part,
                    chunk_index=idx,
                    metadata={**({"title": doc.title} if doc.title else {}), **doc.metadata, **(extra_meta or {})}
                )
            )
            idx+=1

    if doc.doc_type==DocType.MEETING:
        if doc.metadata.get("decisions"):
            add_chunks("Decisions: "+"; ".join(doc.metadata["decisions"]),
                       {"section":"decisions"})
        if doc.metadata.get("action_items"):
            add_chunks("Action Items: "+"; ".join(doc.metadata["action_items"]),
                       {"section":"action_items"})
        if doc.metadata.get("follow_ups"):
            add_chunks("Follow-ups: "+"; ".join(doc.metadata["follow_ups"]),
                       {"section":"follow_ups"})
        # Older normalized records also contain these structured sections in body.
        body = doc.body
        for key, label in (("follow_ups", "Follow-ups"), ("action_items", "Action Items"), ("decisions", "Decisions")):
            if doc.metadata.get(key):
                body = body.removesuffix(label + ": " + "; ".join(doc.metadata[key])).rstrip()
        add_chunks(body, {"section": "body"})

    elif doc.doc_type==DocType.EMAIL:
        add_chunks(doc.title+"\n"+doc.body,{"section":"email"})
    elif doc.doc_type==DocType.TICKET:
        add_chunks(doc.body,{"section":"description"})
    else:
        add_chunks(doc.body,{"section":"general"})
    for chunk in chunks:
        identity = f"selene:chunk:{doc_id}:{chunk.chunk_index}:{chunk.text}"
        chunk.chunk_id = str(uuid5(NAMESPACE_URL, identity))
    return chunks

def simple_chunk(text: str, doc_id: str, chunk_size: int = 500,
               overlap: int = 50, metadata: dict | None = None) -> list[TextChunk]:
    """Split text into overlapping word-based chunks."""
    words = text.split()
    if not words:
        return []
    chunks = []
    idx = 0
    chunk_num = 0
    while idx < len(words):
        end = min(idx + chunk_size, len(words))
        chunk_text_content = " ".join(words[idx:end])
        chunks.append(TextChunk(
            doc_id=doc_id,
            text=chunk_text_content,
            chunk_index=chunk_num,
            metadata=metadata or {},
        ))
        chunk_num += 1
        idx += chunk_size - overlap
        if end == len(words):
            break
    return chunks
