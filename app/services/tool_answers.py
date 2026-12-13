"""Answer a question from the admission database when an approved tool fits (Phase 6, step 4).

    question -> router (rules, then the model) -> ONE fixed read-only query -> answer text built by
    templates (app/tools/format.py)

This runs BEFORE the document pipeline and only ever returns an answer when everything went right.
In every other case it returns None and the chat carries on exactly as before:
  - database tools are off (no TOOLS_DB_PASSWORD) or this tenant has not opted in,
  - the router chose no tool, or the tool cannot answer without an argument,
  - the query returned no rows, or anything at all went wrong.
The answer is written in `lang` ("hi" = fixed Hindi templates, anything else = English).
Nothing here ever raises into the chat, and the question text is never logged.
"""

import logging

from app.core.config import Settings
from app.db.models import Tenant
from app.llm.base import LLMProvider
from app.services import answering
from app.services.answering import Answer, Citation
from app.tools.executor import run_tool
from app.tools.format import format_result
from app.tools.readonly_db import tenant_connection, tools_engine
from app.tools.router import route_question

log = logging.getLogger(__name__)

SOURCE_NAME = "Admission database"
TENANT_SWITCH = "database_tools"  # tenant.settings["database_tools"] = True


def tenant_opted_in(tenant: Tenant) -> bool:
    return (tenant.settings or {}).get(TENANT_SWITCH) is True


def try_tool_answer(
    settings: Settings, llm: LLMProvider, tenant: Tenant, question: str, lang: str = "en"
) -> Answer | None:
    if not tenant_opted_in(tenant) or settings.tools_url() is None:
        return None
    try:
        engine = tools_engine(settings)
        if engine is None:
            return None
        question = answering.clean_question(question, settings.max_question_chars)
        routed = route_question(question, llm if settings.tools_model_routing else None)
        if routed.call.tool is None:
            return None
        with tenant_connection(engine, tenant.id) as conn:
            result = run_tool(conn, tenant.id, routed.call)
        formatted = format_result(result, lang) if result is not None else None
        if formatted is None:
            return None
    except Exception:  # noqa: BLE001 - a database problem must never break the chat
        log.exception("Database tool failed; answering from the documents instead")
        return None
    log.info("answered from the database: tool=%s routed_by=%s", routed.call.tool, routed.source)
    return Answer(
        text=formatted.text,
        citations=[
            Citation(
                n=1,
                source_name=SOURCE_NAME,
                heading=formatted.heading,
                page=None,
                snippet=formatted.snippet,
            )
        ],
        top_score=1.0,  # an exact lookup, not a similarity score
        keyword_coverage=1.0,
    )
