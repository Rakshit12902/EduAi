<div align="center">

  <!-- HERO BANNER & LOGO -->
  <br />
  <a href="https://edu-ai-omega-roan.vercel.app/">
    <img src="https://raw.githubusercontent.com/andreasbm/readme-template/master/assets/star.gif" width="30" height="30" />
    <img src="https://readme-typing-svg.demolab.com?font=Outfit&weight=700&size=36&duration=3000&pause=1000&color=6366F1&center=true&vCenter=true&width=640&height=70&lines=EduAI+%E2%80%94+RAG+Teaching+Assistant;PDFs+%2B+YouTube+Video+Q%26A;Groq+LPU+%2B+Gemini+3.8%2F3.6+Dual+Engine;Qdrant+3072-Dim+Vector+Search" alt="EduAI Typing Header" />
  </a>

  <p align="center">
    <b>A document- and video-grounded AI learning workspace designed to eliminate hallucinations using token-budgeted vector RAG, verifiable page/timestamp citations, sliding-window rate limiting, and real-time SSE streaming.</b>
  </p>

  <p align="center">
    <a href="https://edu-ai-omega-roan.vercel.app/login">
      <img src="https://img.shields.io/badge/🚀_LAUNCH_LIVE_APP-000000?style=for-the-badge&logo=vercel&logoColor=white" alt="Live App" />
    </a>
    <a href="https://github.com/Rakshit12902/EduAi">
      <img src="https://img.shields.io/badge/⭐_STAR_REPOSITORY-4F46E5?style=for-the-badge&logo=github&logoColor=white" alt="GitHub Repo" />
    </a>
  </p>

  <!-- TECH BADGE SUITE -->
  <p align="center">
    <img src="https://img.shields.io/badge/Next.js_16-000000?style=for-the-badge&logo=nextdotjs&logoColor=white" alt="Next.js 16" />
    <img src="https://img.shields.io/badge/React_19-20232A?style=for-the-badge&logo=react&logoColor=61DAFB" alt="React 19" />
    <img src="https://img.shields.io/badge/FastAPI_0.111-005571?style=for-the-badge&logo=fastapi&logoColor=white" alt="FastAPI" />
    <img src="https://img.shields.io/badge/Supabase-3ECF8E?style=for-the-badge&logo=supabase&logoColor=white" alt="Supabase" />
    <img src="https://img.shields.io/badge/Qdrant_Vector_DB-C4342E?style=for-the-badge&logo=qdrant&logoColor=white" alt="Qdrant" />
    <img src="https://img.shields.io/badge/Redis-DC382D?style=for-the-badge&logo=redis&logoColor=white" alt="Redis" />
    <img src="https://img.shields.io/badge/Groq_LPU-FF6C37?style=for-the-badge" alt="Groq" />
    <img src="https://img.shields.io/badge/Gemini_3.8_&_3.6_Flash-4285F4?style=for-the-badge&logo=google&logoColor=white" alt="Gemini" />
    <img src="https://img.shields.io/badge/Tailwind_v4-38B2AC?style=for-the-badge&logo=tailwind-css&logoColor=white" alt="TailwindCSS" />
  </p>

  <sub>Architected & Crafted by <a href="https://github.com/Rakshit12902"><strong>Rakshit (@Rakshit12902)</strong></a></sub>

</div>

---

<div align="center">
  <h3>💡 Why EduAI? (The Difference)</h3>
</div>

<table width="100%">
  <tr>
    <td width="50%" valign="top">
      <h4>❌ Standard AI Chatbots</h4>
      <ul>
        <li><b>Hallucinates facts</b> when asked about syllabus notes, textbook pages, or lecture videos.</li>
        <li>No source transparency, page verification, or video timestamp jump links.</li>
        <li>Unbounded prompts hit API rate limits quickly on free/low-tier models.</li>
        <li>Single-point-of-failure LLM API dependence.</li>
      </ul>
    </td>
    <td width="50%" valign="top">
      <h4>⚡ EduAI Platform</h4>
      <ul>
        <li><b>Verified Grounded Context</b>: Inline <code>[S#]</code> citations mapped to real <code>Page N</code> numbers and clickable YouTube <code>MM:SS ↗</code> jump links.</li>
        <li><b>Unified Docs + Video Workspace</b>: Query PDFs, DOCX, images, and YouTube lectures together in one chat.</li>
        <li><b>Token-Budgeted RAG</b>: Compact static prompt, recent-turn history trimming, and reading-order sorting keep payloads lean.</li>
        <li><b>Dual-LLM Fault Tolerance</b>: Bidirectional first-chunk-safe failover between Groq LPU and Google Gemini Flash.</li>
      </ul>
    </td>
  </tr>
</table>

---

## ⚡ Feature Highlights Showcase

<table width="100%">
  <tr>
    <td width="50%" valign="top">
      <h3>💬 Workspace Chat & Stream Engine</h3>
      <p>Start asking questions right from the dashboard. EduAI streams answers in real time via Server-Sent Events (SSE) with responsive mobile sticky navigation and per-chat model selection.</p>
      <ul>
        <li><b>Token-by-Token SSE Stream</b> with 30s chunk timeout</li>
        <li><b>Reasoning Tag Filter</b> (strips <code>&lt;think&gt;...&lt;/think&gt;</code>) + Groq <code>reasoning_effort</code> guards</li>
        <li><b>First-Chunk-Safe Provider Fallback</b> (Groq ↔ Gemini)</li>
        <li><b>Action Toolbar</b>: Copy, Regenerate, Thumbs Rating</li>
      </ul>
    </td>
    <td width="50%" valign="top">
      <h3>📄 Document RAG & Smart Vision OCR</h3>
      <p>Upload PDFs, DOCX, Markdown, TXT files, or images into chat workspaces. EduAI extracts per-page text with PyMuPDF, runs deduplicated Gemini Vision OCR only where needed, and indexes 3072-dim vectors into Qdrant Cloud.</p>
      <ul>
        <li><b>Per-Page Tracking</b> (<code>1000/120</code> chunks with real <code>page_number</code>)</li>
        <li><b>Smart Vision Gate</b>: Scanned pages (<code>&lt;50 chars</code>) &amp; SHA-256 deduplicated diagrams</li>
        <li><b>Summary Intent Sampling</b>: Evenly samples <code>0%→100%</code> across long docs</li>
      </ul>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <h3>🎥 Tiered YouTube Video Q&A</h3>
      <p>Paste any public YouTube URL into chat to ask questions across spoken explanations, slides, and timestamps without downloading video blobs to S3 or Render.</p>
      <ul>
        <li><b>Tier 0 — Supadata API</b> (optional <code>SUPADATA_API_KEY</code>): fast verbatim timestamped captions</li>
        <li><b>Tier 1/2 — <code>youtube-transcript-api</code></b> (direct + optional <code>YOUTUBE_PROXY_URL</code>)</li>
        <li><b>Tier 3 — Auto Gemini Fallback</b> (<code>≤30 min</code>): automatic <code>503</code>-retried AI study notes when captions are missing or server IP is blocked, plus opt-in <i>Slides &amp; visuals</i> toggle</li>
      </ul>
    </td>
    <td width="50%" valign="top">
      <h3>🎯 Citations, Security & Rate Limiting</h3>
      <p>Built for multi-tenant isolation and free/starter cloud reliability:</p>
      <ul>
        <li>🟢 <b>Grounded Citations</b>: Real <code>Page N</code>, clickable <code>MM:SS ↗</code> YouTube deep links, and <code>AI notes</code> indicator when Gemini extracted visuals</li>
        <li>🟡 <b>General Knowledge</b>: Cleanly labeled when no source excerpts match</li>
        <li>🛡️ <b>Sliding-Window Redis Limiter</b>: Atomic Lua scripts with 30s fail-open circuit breaker + SSRF/XXE/decompression-bomb guards</li>
      </ul>
    </td>
  </tr>
</table>

---

## 🎨 Visual Color Palette & Accent Themes

EduAI features a Material Design 3 theme system synced across PostgreSQL user settings and local state:

| Accent Theme | Primary Color | Hex Code | Visual Preview |
| :--- | :--- | :--- | :---: |
| **Emerald** | `#10b981` | Green | `██████████` |
| **Teal** | `#14b8a6` | Deep Cyan | `██████████` |
| **Sky** | `#0ea5e9` | Vivid Blue | `██████████` |
| **Violet** | `#8b5cf6` | Royal Purple | `██████████` |

---

## 🏗️ System Architecture & Data Flow

```mermaid
flowchart TB
    subgraph Client ["Frontend (Next.js 16 App Router / Vercel)"]
        UI["React 19 Dashboard & Chat UI"]
        ModelSel["ModelSelector (Gemini 3.8/3.6 + Groq)"]
        Query["TanStack React Query v5"]
        Theme["Material 3 Theme Context"]
    end

    subgraph AuthDB ["Auth, State & Rate Limiting"]
        SupabaseAuth["Supabase Auth (JWT)"]
        Postgres["PostgreSQL (AsyncPG / SQLAlchemy + Alembic)"]
        Redis["Redis (Atomic Sliding-Window Rate Limiter)"]
    end

    subgraph Backend ["Backend API Engine (FastAPI / Render Docker)"]
        API["FastAPI REST & SSE Router"]
        JWTVerify["python-jose JWT Middleware"]
        DocWorker["Document Worker (PyMuPDF + Smart Vision)"]
        VidWorker["Video Worker (Supadata -> yt-transcript -> Gemini)"]
        Budget["TokenBudget & History Trimmer"]
        RAG["RAG Service Engine"]
    end

    subgraph StorageVector ["Cloud Storage & Vector DB"]
        S3["AWS S3 Bucket (Documents Only)"]
        Qdrant["Qdrant Cloud (3072-dim Vector DB)"]
    end

    subgraph AI ["AI Inference, Captions & Embeddings"]
        Groq["Groq LPU (GPT-OSS 120B/20B, Qwen 3.8 27B)"]
        Gemini["Google Gemini 3.8/3.6 Flash & Embedding-001"]
        Supadata["Supadata Transcript API (Optional Tier 0)"]
    end

    UI -->|JWT Auth Header| API
    UI <--> ModelSel
    UI <-->|Auth Tokens| SupabaseAuth
    UI <--> Theme
    API -->|Validate Token| JWTVerify
    API <-->|Rate Check| Redis
    API <-->|SQL Queries| Postgres
    API -->|Upload File| DocWorker
    API -->|Add YouTube URL| VidWorker
    DocWorker -->|Save File| S3
    VidWorker -.->|Optional Captions| Supadata
    VidWorker -.->|Visual / Auto Fallback| Gemini
    DocWorker -->|Embed Batch| Gemini
    VidWorker -->|Embed Batch| Gemini
    DocWorker -->|Upsert Points| Qdrant
    VidWorker -->|Upsert Points| Qdrant
    API -->|Query + Budget| RAG
    RAG <--> Budget
    RAG <-->|Search / Summary Sample| Qdrant
    RAG -->|Stream Response| Groq
    RAG -->|Stream Response| Gemini
    Groq -.->|First-Chunk Fallback| Gemini
    API -->|SSE Tokens + Sources| UI
```

---

## 📊 Unified Document & Video Ingestion Pipeline

```text
 1. Source Input
    ├─► File Upload: PDF / DOCX / TXT / MD / Image ──► AWS S3 + Document (status=QUEUED)
    └─► YouTube URL: Validated (no playlists/live/SSRF) ──► Document (source_type="youtube", status=QUEUED)
 2. Async Extraction Worker (FastAPI BackgroundTasks + startup stale-job recovery)
    ├─► Documents: PyMuPDF per-page units + Smart Vision OCR (scanned pages & large deduped diagrams)
    └─► YouTube:
         • Tier 0: Supadata API (mode=native verbatim captions, if SUPADATA_API_KEY set)
         • Tier 1/2: youtube-transcript-api (direct + optional YOUTUBE_PROXY_URL)
         • Tier 3: Auto Gemini Flash fallback (<= 30 min, 503-retried) when no captions / server IP blocked
 3. Unit-Aware Chunking & Embedding
    ├─► Docs: ~1000-char chunks (120 overlap) preserving real `page_number` & `locator="Page N"`
    ├─► Videos: Timestamped windows (~1050 chars ASCII / ~450 chars non-ASCII) preserving `start_seconds`/`end_seconds` & `MM:SS`
    └─► Batched `gemini-embedding-001` (3072-dim) ──► Qdrant Cloud + PostgreSQL `document_chunks`
 4. Retrieval, Token Budgeting & Streaming
    └─► Query ──► Summary-mode sampling OR Qdrant similarity search ──► Reading-order sort
        ──► Per-provider `TokenBudget` ──► Groq / Gemini SSE stream with `[S#]` citation verification
```

---

## 💻 Tech Stack & Architectural Decisions

| Component | Choice | Why This Technology? |
| :--- | :--- | :--- |
| **Frontend Framework** | **Next.js 16 (React 19)** | App Router, Turbopack, and responsive client streaming UI. |
| **State Management** | **TanStack Query v5** | Async state management, query caching, and workspace sync. |
| **API Framework** | **FastAPI (Python 3.11)** | High-performance async REST + SSE streaming with OpenAPI schemas. |
| **Database & Migrations** | **SQLAlchemy 2.0 + AsyncPG + Alembic** | Non-blocking PostgreSQL queries with versioned schema migrations. |
| **Rate Limiting** | **Redis (Atomic Lua Sliding Window)** | Prevents burst abuse with a 30s fail-open cooldown circuit breaker. |
| **Vector Database** | **Qdrant Cloud** | 3072-dim vector similarity search with multi-tenant `user_id`/`chat_id` filtering. |
| **LLM Inference** | **Groq LPU & Gemini 3.8 / 3.6 Flash** | Fast reasoning (`GPT-OSS 120B/20B`, `Qwen 3.8 27B`) + multimodal Gemini Flash with automatic failover. |
| **Video Transcripts** | **Supadata + `youtube-transcript-api` + Gemini** | Fast verbatim captions when available, automatic Gemini notes fallback when blocked or uncaptioned. |
| **Embedding Engine** | **Google `gemini-embedding-001`** | Cloud 3072-dim embeddings keeping backend RAM low for container hosting. |
| **Cloud Infrastructure** | **Vercel & Render Docker** | Global edge frontend paired with Dockerized FastAPI backend. |

---

## 📁 Repository Directory Structure

```text
c:/aidost/
├── frontend/                              # Next.js 16 React 19 Frontend
│   ├── src/
│   │   ├── app/                           # App Router Pages & Layouts
│   │   │   ├── dashboard/                 # Main Dashboard & Workspace Chat ([id])
│   │   │   ├── history/                   # Past Conversations History
│   │   │   ├── library/                   # Uploaded Document Library
│   │   │   ├── settings/                  # User Preferences & Theme Customizer
│   │   │   ├── login/                     # Authentication Login
│   │   │   ├── register/                  # Registration Flow
│   │   │   └── reset-password/            # Password Reset Flow
│   │   ├── components/                    # Component Architecture
│   │   │   ├── chat/                      # ChatInput, ChatMessage, ModelSelector, NewChatModal
│   │   │   ├── dashboard/                 # DocumentUploadZone
│   │   │   ├── layout/                    # Sidebar, SidebarContext, UserMenu
│   │   │   └── theme/                     # ThemeProvider & Accent Color Context
│   │   └── lib/                           # Supabase Client & Axios Configuration
│   ├── package.json
│   └── tailwind.config.ts
│
├── backend/                               # FastAPI Python Backend
│   ├── app/
│   │   ├── api/                           # REST & SSE Controllers (chats, documents, videos, messages, settings)
│   │   ├── core/                          # AWS S3, Supabase Auth, Config, Qdrant, RAG, TokenBudget, RateLimiter
│   │   ├── db/                            # Async Engine & async_sessionmaker Setup
│   │   ├── models/                        # SQLAlchemy Models (Chat, Document, Message, Settings, User)
│   │   ├── schemas/                       # Pydantic Schemas
│   │   └── services/                      # Document & Video Parsers/Workers, YouTube Utils
│   ├── alembic/                           # Schema Migrations (incl. video source columns)
│   ├── scripts/                           # CLI diagnostics (probe_youtube_transcript.py)
│   ├── Dockerfile                         # Production Dockerfile
│   └── requirements.txt                   # Strictly Pinned Python Dependencies
│
└── README.md                              # EduAI Project Documentation
```

---

## ⚡ Quick Start & Local Setup Guide

<table width="100%">
  <tr>
    <td width="50%" valign="top">
      <h3>1. Backend Setup (FastAPI)</h3>
      <pre><code>cd backend
python -m venv venv
.\venv\Scripts\Activate.ps1   # Windows
# source venv/bin/activate    # Linux/Mac
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload --port 8000</code></pre>
      <p><b>Server:</b> <code>http://localhost:8000</code><br /><b>API Docs:</b> <code>http://localhost:8000/docs</code></p>
    </td>
    <td width="50%" valign="top">
      <h3>2. Frontend Setup (Next.js)</h3>
      <pre><code>cd frontend
npm install
npm run dev</code></pre>
      <p><b>Web App:</b> <code>http://localhost:3000</code></p>
    </td>
  </tr>
</table>

---

## 🔑 Environment Variables Reference

<details>
<summary><b>View Frontend Environment Variables (<code>frontend/.env.local</code>)</b></summary>
<br />

```env
NEXT_PUBLIC_SUPABASE_URL=https://your-project.supabase.co
NEXT_PUBLIC_SUPABASE_ANON_KEY=your-supabase-anon-key
NEXT_PUBLIC_API_URL=http://localhost:8000
```
</details>

<details>
<summary><b>View Backend Environment Variables (<code>backend/.env</code>)</b></summary>
<br />

```env
# Database (Supabase PostgreSQL Connection URI)
DATABASE_URL="postgresql://postgres:password@db.your-project.supabase.co:5432/postgres"

# Supabase Auth & JWT
SUPABASE_URL="https://your-project.supabase.co"
SUPABASE_SERVICE_ROLE_KEY="your-service-role-key"
SUPABASE_JWT_SECRET="your-supabase-jwt-secret"

# AI Inference & Embeddings
GROQ_API_KEY="gsk_your_groq_key"
GEMINI_API_KEY="your_google_gemini_api_key"

# Vector Database (Qdrant Cloud)
QDRANT_URL="https://your-cluster.aws.cloud.qdrant.io:6333"
QDRANT_API_KEY="your_qdrant_api_key"

# Storage (AWS S3)
AWS_BUCKET_NAME="eduai-documents"
AWS_REGION="ap-south-1"
AWS_ACCESS_KEY_ID="AKIA..."
AWS_SECRET_ACCESS_KEY="secret..."

# Redis Rate Limiting (Optional — fails open when unset/unreachable)
REDIS_URL="rediss://default:token@your-redis-host:6379"

# YouTube Transcript & RAG Tuning (Optional)
SUPADATA_API_KEY="sd_your_supadata_api_key"
YOUTUBE_PROXY_URL=""
RAG_MIN_SCORE="0.42"
MAX_VIDEO_DURATION_SECONDS="5400"
MAX_GEMINI_VIDEO_DURATION_SECONDS="1800"
MAX_MESSAGES_PER_MINUTE_PER_USER="10"
MAX_DOCUMENTS_PER_HOUR_PER_USER="20"
MAX_VIDEOS_PER_HOUR_PER_USER="10"
MAX_VISUAL_VIDEOS_PER_HOUR_PER_USER="3"
```
</details>

---

## 📡 API Endpoint Reference

| Method | Route | Description | Auth Required |
| :--- | :--- | :--- | :---: |
| `GET` | `/health` | Server health check endpoint | ❌ |
| `GET` | `/api/v1/chats/` | List user chat sessions | 🔒 Yes |
| `POST` | `/api/v1/chats/` | Create a new chat session | 🔒 Yes |
| `DELETE` | `/api/v1/chats/{chat_id}` | Delete chat session, S3 objects & Qdrant vectors | 🔒 Yes |
| `GET` | `/api/v1/chats/{chat_id}/messages/` | Get chat message history & sources | 🔒 Yes |
| `POST` | `/api/v1/chats/{chat_id}/messages/` | Stream AI response via SSE (rate-limited) | 🔒 Yes |
| `POST` | `/api/v1/chats/{chat_id}/messages/{message_id}/feedback` | Submit thumbs up/down feedback | 🔒 Yes |
| `POST` | `/api/v1/chats/{chat_id}/documents` | Upload PDF/Doc/Image for RAG indexing | 🔒 Yes |
| `POST` | `/api/v1/chats/{chat_id}/videos` | Queue public YouTube URL for transcript/visual indexing | 🔒 Yes |
| `GET` | `/api/v1/documents/{doc_id}/status` | Poll background document/video indexing progress | 🔒 Yes |
| `GET` | `/api/v1/settings/` | Get user theme & LLM settings | 🔒 Yes |
| `PATCH` | `/api/v1/settings/` | Update theme, accent color, language, or model | 🔒 Yes |

---

## 🚢 Cloud Production Deployment

- **Backend (Render Docker Container)**: Built using `backend/Dockerfile`. Render runs `alembic upgrade head` and launches `uvicorn app.main:app` on container startup. Set `SUPADATA_API_KEY` (for fast verbatim YouTube captions without proxy costs) and `REDIS_URL` (for atomic rate limiting) in Render Environment Variables. You can also test transcript reachability from Render Shell via `python backend/scripts/probe_youtube_transcript.py <VIDEO_ID>`.
- **Frontend (Vercel)**: Deployed from `./frontend` directory. `NEXT_PUBLIC_API_URL` points to the live Render backend.

---

<div align="center">
  <br />
  <img src="https://raw.githubusercontent.com/andreasbm/readme-template/master/assets/star.gif" width="20" height="20" />
  <p><b>EduAI — Intelligent Learning Platform</b></p>
  <sub>Designed & Developed with ❤️ by <a href="https://github.com/Rakshit12902">Rakshit</a></sub>
</div>
