from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

# The Postgres role that may only read the admission fact tables (migration 0004).
TOOLS_DB_ROLE = "admission_tools_ro"


class Settings(BaseSettings):
    """All configuration comes from environment variables or the .env file."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "dev"
    secret_key: str = "change-me"

    database_url: str = "postgresql+psycopg://admission:admission@localhost:5433/admission"

    llm_provider: str = "ollama"
    ollama_base_url: str = "http://localhost:11434"
    chat_model: str = "llama3.2:3b"
    embed_model: str = "bge-m3"
    llm_timeout_seconds: float = 120.0

    # Phase 2: knowledge base
    # TEMPORARY admin protection until real JWT login arrives in Phase 8.
    admin_api_key: str = ""
    upload_dir: str = "data/uploads"
    max_upload_mb: int = 10
    embed_dim: int = 1024  # bge-m3 produces 1024-dim vectors
    embed_batch_size: int = 16
    chunk_size: int = 1000  # characters per chunk
    chunk_overlap: int = 150

    # Phase 3: retrieval and answering
    retrieval_k: int = 5  # chunks given to the LLM as context
    retrieval_candidates: int = 20  # candidates pulled from each of vector + keyword search
    rrf_k: int = 60
    # Below this best cosine similarity AND weak keyword overlap -> do not even call the LLM.
    # Calibrate with: python -m scripts.eval_retrieval
    min_vector_score: float = 0.46  # calibrated: valid questions scored >= 0.52
    min_keyword_coverage: float = 0.6
    answer_temperature: float = 0.1
    max_question_chars: int = 500

    # Phase 4: public chat (no login)
    session_ttl_hours: int = 24
    max_user_messages_per_session: int = 40
    history_turns: int = 3  # previous exchanges shown to the model for follow-up questions
    rate_limit_ip_per_minute: int = 30
    rate_limit_session_per_minute: int = 10
    trust_forwarded_for: bool = False  # only True when running behind your own reverse proxy
    max_concurrent_generations: int = 2  # CPU Ollama handles few parallel generations
    generation_wait_seconds: float = 25.0

    # Phase 5: website scraper. Every setting has a safe default because .env is not overwritten.
    db_connect_timeout_seconds: int = 5  # fail fast (-> HTTP 503) when Postgres/Docker is down
    scrape_user_agent: str = "AdmissionBotCrawler/1.0 (+admissions chatbot; respects robots.txt)"
    scrape_delay_seconds: float = 1.0  # politeness delay between requests to one host
    scrape_timeout_seconds: float = 10.0
    scrape_max_bytes: int = 2_000_000  # per page
    scrape_max_redirects: int = 3
    scrape_max_pages_cap: int = 100  # hard upper limit whatever staff ask for
    scrape_max_depth: int = 3  # link hops from the start page
    # True ONLY to crawl the local demo site (localhost). Never enable on a public server:
    # it switches off the SSRF protection against private/internal addresses.
    scrape_allow_private_hosts: bool = False
    max_website_sources_per_tenant: int = 3
    default_refresh_hours: int = 24
    # Phase 9: public address of this app (e.g. https://bot.college.edu). The hosted chat page runs
    # on it, so its API calls are accepted even though it is not in a tenant's allowed websites.
    public_base_url: str = ""

    # Phase 8: staff login (JWT). Tokens are signed with a key derived from SECRET_KEY.
    jwt_access_minutes: int = 30
    jwt_refresh_days: int = 7
    login_per_ip_per_minute: int = 10
    login_per_email_per_minute: int = 5
    min_password_length: int = 10

    # Phase 7: application forms. Safe defaults, because .env is not overwritten by new zips.
    application_default_retention_days: int = 90  # submitted applications are deleted after this
    application_draft_days: int = 14  # unsubmitted drafts are deleted after this many days idle
    application_new_drafts_per_hour_per_ip: int = 10  # stops anonymous database stuffing
    application_writes_per_minute: int = 30  # saves/submits per application
    max_open_drafts_per_tenant: int = 2000
    purge_interval_minutes: int = 60  # in-app deletion of expired applications; 0 switches it off
    max_applications_export: int = 5000

    # Phase 6 step 3: database tools run through a read-only Postgres role. Both settings empty =
    # the tools are off and the chat answers from the documents only (the safe default).
    # Set the password with:  python -m scripts.enable_tools_login --write-env .env
    tools_db_password: str = ""
    # Optional full URL; if empty it is derived from DATABASE_URL (same host, the read-only role).
    tools_database_url: str = ""
    # Let the language model pick a tool when the keyword rules find none (needed for Tamil/Hindi;
    # about 1.3 s per such question on CPU). False = rules only: instant, documents answer the rest.
    tools_model_routing: bool = True

    def tools_url(self) -> str | None:
        """Connection URL of the read-only role, or None when database tools are off."""
        if self.tools_database_url.strip():
            return self.tools_database_url.strip()
        if not self.tools_db_password.strip():
            return None
        url = make_url(self.database_url)
        if not url.drivername.startswith("postgresql"):
            return None
        url = url.set(username=TOOLS_DB_ROLE, password=self.tools_db_password.strip())
        return url.render_as_string(hide_password=False)


MIN_SECRET_KEY_LENGTH = 32
_PLACEHOLDERS = ("change-me", "change_me", "changeme")


def secret_key_problem(secret: str) -> str | None:
    """Why this SECRET_KEY must not be used outside dev mode, or None when it is acceptable.

    It signs visitor tokens, application links and staff logins, so a guessable value would let
    anyone forge them. The text never repeats the key itself.
    """
    lowered = secret.strip().lower()
    if any(p in lowered for p in _PLACEHOLDERS):
        return "still a placeholder (it contains 'change-me', as in .env.example)"
    length = len(secret.strip())
    if length < MIN_SECRET_KEY_LENGTH:
        return f"too short ({length} characters; at least {MIN_SECRET_KEY_LENGTH} needed)"
    return None


@lru_cache
def get_settings() -> Settings:
    return Settings()
