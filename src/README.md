# Source Directory

| Directory | Feature |
| --- | --- |
| `feature_01_technical_search/` | 01 Technical Search |
| `feature_02_literature_analysis/` | 02 Literature Analysis |
| `feature_02_literature_analysis/feature_02_01_chat/` | 2.1 Chat, memory and session goals |
| `feature_02_literature_analysis/feature_02_02_paper_analysis/` | 2.2 Paper Analysis, PDF parsing and figure review |
| `feature_02_literature_analysis/feature_02_03_multi_paper_discussion/` | 2.3 Multi-Paper Discussion and model comparison |
| `feature_03_field_landscape/` | 03 Field Landscape, corpus retrieval, cards, graphs, trends and innovation |
| `shared/` | Authentication, PostgreSQL storage, workspace, translation and Skill loader |
| `patentmind/` | Legacy patent application |

Each feature owns its code and dedicated Skills. Shared literature-analysis Skills live in `feature_02_literature_analysis/skills/`. The field ontology lives in `feature_03_field_landscape/ontology/`.

Python package names use `feature_01_...` so they are valid import identifiers and retain their numbered order. The frontend uses `01_...`, `02_...` and `03_...` directly.

Start the application with `python serve_zhizhi.py` from the project root. `serve_zhizhi.py` connects HTTP routes to these feature modules.
