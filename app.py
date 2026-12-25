from __future__ import annotations

import math
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from sqlalchemy import select

from src.patentmind.config import APP_NAME, PROJECT_ROOT, REAL_DATA_PATH
from src.patentmind.database import build_engine, initialize_database, session_scope
from src.patentmind.importer import import_csv, read_csv, validate_dataframe
from src.patentmind.models import Patent, TechnologyConcept
from src.patentmind.repository import get_patent, list_patents, search_patents, summary_counts

st.set_page_config(page_title=APP_NAME, page_icon="◎", layout="wide")

st.markdown(
    """
    <style>
      .block-container {padding-top: 1rem; padding-bottom: 4rem; max-width: 1480px;}
      [data-testid="stSidebar"] {background:#172235; border-right:0;}
      [data-testid="stSidebar"] * {color:#d9e4f2;}
      [data-testid="stSidebar"] .stButton > button {background:transparent; border:0; color:#cdd9e8; text-align:left; border-radius:10px;}
      [data-testid="stSidebar"] .stButton > button:hover {background:#263650; color:#ffffff;}
      [data-testid="stMetric"] {background:#fff; border:1px solid #e5e9f0; border-radius:16px; padding:16px 18px; box-shadow:0 4px 16px rgba(30,55,90,.04);}
      [data-testid="stMetricValue"] {color:#20283a; font-weight:750;}
      .pm-topbar {display:flex; align-items:center; justify-content:space-between; padding:8px 0 16px; border-bottom:1px solid #edf0f5; margin-bottom:34px;}
      .pm-brand {font-size:1.35rem; font-weight:800; color:#1f2737; letter-spacing:-.03em;}
      .pm-brand span {font-size:.82rem; color:#7f8aa0; font-weight:500; margin-left:10px; letter-spacing:0;}
      .pm-rail-title {font-size:1.25rem; font-weight:800; color:#ffffff; padding:8px 0 22px;}
      .pm-rail-caption {font-size:.75rem; color:#8292a8; letter-spacing:.08em; text-transform:uppercase; margin:10px 0 8px;}
      .pm-rail-note {font-size:.78rem; color:#9fb0c6; border-top:1px solid #314157; padding-top:16px; margin-top:24px; line-height:1.6;}
      .pm-kicker {letter-spacing:.12em; text-transform:uppercase; color:#20a9b7; font-size:.76rem; font-weight:800;}
      .pm-muted {color:#7d8799;}
      .pm-hero {background:linear-gradient(135deg,#f0fbfc 0%,#f8fbff 55%,#eef4ff 100%); border:1px solid #dceff3; border-radius:24px; padding:42px 48px; margin-bottom:30px;}
      .pm-hero h1 {font-size:2.8rem; letter-spacing:-.05em; margin:.4rem 0 .75rem; color:#1e2737;}
      .pm-hero p {font-size:1.05rem; color:#667287; max-width:680px; line-height:1.8;}
      .pm-card {background:#fff; border:1px solid #e5e9f0; border-radius:18px; padding:22px 22px 18px; margin:8px 0 16px; box-shadow:0 6px 20px rgba(30,55,90,.05); min-height:130px;}
      .pm-card h3 {color:#20283a; margin:0 0 8px; font-size:1.15rem;}
      .pm-card .pm-icon {font-size:1.6rem; margin-bottom:12px;}
      .pm-tag {display:inline-block; background:#eaf8fa; color:#128d9a; padding:4px 9px; border-radius:999px; margin:2px 5px 2px 0; font-size:.82rem;}
      .pm-section-title {font-size:1.35rem; font-weight:750; color:#20283a; margin:28px 0 14px;}
      .pm-form-shell {background:#fff; border:1px solid #e5e9f0; border-radius:20px; padding:24px 28px 10px; box-shadow:0 6px 20px rgba(30,55,90,.04);}
      .pm-result-head {background:#f7fafc; border:1px solid #e6edf2; border-radius:14px; padding:15px 18px; margin:18px 0;}
      div.stButton > button {border-radius:10px; border:1px solid #d7e1ea; color:#2b374a; font-weight:650;}
      div.stButton > button[kind="primary"] {background:#16a8b7; border-color:#16a8b7; color:white;}
      div[data-testid="stForm"] {border:0; padding:0;}
    </style>
    """,
    unsafe_allow_html=True,
)


@st.cache_resource
def get_engine():
    engine = build_engine()
    initialize_database(engine)
    return engine


def names(values, attr: str) -> str:
    return "、".join(getattr(item, attr).name for item in values) or "—"


def render_patent_card(result) -> None:
    patent = result.patent
    orgs = names(patent.organizations, "organization")
    concepts = "".join(f'<span class="pm-tag">{link.concept.name}</span>' for link in patent.concepts)
    date_text = str(patent.publication_date or "未知")
    st.markdown(
        f"""
        <div class="pm-card">
          <div class="pm-kicker">{patent.publication_number} · 相关度 {result.score:.1f}</div>
          <h3 style="margin:.45rem 0 .55rem">{patent.title}</h3>
          <div class="pm-muted">{orgs} · 公开日 {date_text} · {patent.legal_status}</div>
          <p style="margin:.8rem 0">{patent.abstract}</p>
          <div>{concepts}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    if st.button("查看详情", key=f"detail_{patent.id}"):
        st.session_state.selected_patent_id = patent.id
        st.session_state.page = "专利详情"
        st.rerun()


def graph_figure(patents: list[Patent]) -> go.Figure:
    nodes: dict[str, dict] = {}
    edges: set[tuple[str, str]] = set()

    def add_node(key: str, label: str, kind: str, color: str) -> None:
        nodes[key] = {"label": label, "kind": kind, "color": color}

    for patent in patents:
        pkey = f"P:{patent.id}"
        add_node(pkey, patent.publication_number, "专利", "#4F8CFF")
        for link in patent.organizations:
            okey = f"O:{link.organization.id}"
            add_node(okey, link.organization.name, "申请人", "#FF9F43")
            edges.add(tuple(sorted((pkey, okey))))
        for link in patent.concepts[:3]:
            ckey = f"C:{link.concept.id}"
            add_node(ckey, link.concept.name, "技术概念", "#19C39C")
            edges.add(tuple(sorted((pkey, ckey))))
        for citation in patent.outgoing_citations:
            target = f"P:{citation.cited_patent_id}"
            if target in nodes:
                edges.add(tuple(sorted((pkey, target))))
    if not nodes:
        return go.Figure()

    positions: dict[str, tuple[float, float]] = {}
    radii = {"专利": 0.65, "申请人": 1.15, "技术概念": 1.65}
    for kind in ("专利", "申请人", "技术概念"):
        group = sorted(key for key, attrs in nodes.items() if attrs["kind"] == kind)
        for index, key in enumerate(group):
            angle = 2 * math.pi * index / max(len(group), 1)
            radius = radii[kind]
            positions[key] = (radius * math.cos(angle), radius * math.sin(angle))

    edge_x, edge_y = [], []
    for left, right in edges:
        x0, y0 = positions[left]
        x1, y1 = positions[right]
        edge_x.extend((x0, x1, None))
        edge_y.extend((y0, y1, None))
    traces = [
        go.Scatter(
            x=edge_x,
            y=edge_y,
            mode="lines",
            line=dict(width=1, color="rgba(130,140,160,.34)"),
            hoverinfo="none",
        )
    ]
    for kind in ("专利", "申请人", "技术概念"):
        group = [node for node, attrs in nodes.items() if attrs["kind"] == kind]
        traces.append(
            go.Scatter(
                x=[positions[node][0] for node in group],
                y=[positions[node][1] for node in group],
                mode="markers+text",
                text=[nodes[node]["label"] for node in group],
                textposition="top center",
                name=kind,
                marker=dict(size=16 if kind == "专利" else 13, color=[nodes[node]["color"] for node in group]),
                hovertemplate="%{text}<extra>" + kind + "</extra>",
            )
        )
    fig = go.Figure(traces)
    fig.update_layout(
        height=680,
        showlegend=True,
        margin=dict(l=10, r=10, t=30, b=10),
        xaxis=dict(visible=False),
        yaxis=dict(visible=False),
        plot_bgcolor="rgba(0,0,0,0)",
        paper_bgcolor="rgba(0,0,0,0)",
    )
    return fig


try:
    engine = get_engine()
except Exception as exc:
    st.error("无法连接 PatentMind 数据库。请先运行 `docker compose up -d`，再刷新页面。")
    st.code(str(exc))
    st.stop()

st.session_state.setdefault("page", "首页")
main_pages = ["首页", "技术探索", "专利检索", "情报报告"]
tool_pages = ["数据管理", "专利详情", "关系图谱"]
current_page = st.session_state.page if st.session_state.page in main_pages + tool_pages else "首页"
st.sidebar.markdown('<div class="pm-rail-title">PatentMind</div>', unsafe_allow_html=True)
st.sidebar.markdown('<div class="pm-rail-caption">Evidence workspace</div>', unsafe_allow_html=True)
rail_items = [("⌂", "首页"), ("01", "技术探索"), ("02", "专利检索"), ("03", "情报报告")]
for icon, rail_page in rail_items:
    label = f"{icon}　{rail_page}"
    if st.sidebar.button(label, key=f"rail_{rail_page}", use_container_width=True):
        st.session_state.page = rail_page
        st.rerun()
st.sidebar.markdown('<div class="pm-rail-note">从技术问题出发，沿着检索、证据和报告逐步形成结论。</div>', unsafe_allow_html=True)
with st.sidebar.expander("开发工具"):
    for tool_page in tool_pages:
        if st.button(tool_page, key=f"tool_{tool_page}", use_container_width=True):
            st.session_state.page = tool_page
            st.rerun()
if current_page in tool_pages:
    st.markdown(
        '<div class="pm-topbar"><div class="pm-brand">开发与查看</div>'
        '<div class="pm-muted">内部工具</div></div>',
        unsafe_allow_html=True,
    )

with session_scope(engine) as session:
    active_page = st.session_state.page
    if active_page == "首页":
        counts = summary_counts(session)
        st.markdown(
            '<div class="pm-hero"><div class="pm-kicker">Patent Intelligence Workspace</div>'
            '<h1>让专利检索，从找到变成看懂</h1>'
            '<p>围绕动力电池热管理，快速发现技术路线、阅读完整专利，并形成可追溯的技术情报。</p></div>',
            unsafe_allow_html=True,
        )
        st.markdown('<div class="pm-section-title">你今天想完成什么？</div>', unsafe_allow_html=True)
        card_cols = st.columns(3)
        cards = [
            ("⌕", "技术探索", "描述你的技术方案，发现相近技术路线和代表性专利。", "开始探索"),
            ("▣", "专利检索", "按关键词、公开号、申请人或 IPC 快速定位专利全文。", "开始检索"),
            ("▤", "情报报告", "将检索结果整理成带有证据来源的技术情报摘要。", "生成报告"),
        ]
        for column, (icon, title, description, label) in zip(card_cols, cards):
            with column:
                st.markdown(
                    f'<div class="pm-card"><div class="pm-icon">{icon}</div><h3>{title}</h3><p class="pm-muted">{description}</p></div>',
                    unsafe_allow_html=True,
                )
                if st.button(label, key=f"home_{title}", use_container_width=True):
                    st.session_state.page = title
                    st.rerun()
        st.markdown('<div class="pm-section-title">当前数据概况</div>', unsafe_allow_html=True)
        cols = st.columns(4)
        cols[0].metric("国内专利", counts["patents"])
        cols[1].metric("申请人", counts["organizations"])
        cols[2].metric("技术概念", counts["concepts"])
        cols[3].metric("分析领域", "动力电池热管理")
        if counts["patents"] == 0:
            st.info("数据库还是空的。请进入“数据管理”导入真实中国专利 CSV。")
        st.caption("当前版本使用可追溯的国内专利数据；大模型将在数据和检索流程稳定后接入。")

    elif active_page == "技术探索":
        st.markdown('<div class="pm-kicker">Technology Discovery</div>', unsafe_allow_html=True)
        st.title("技术查新")
        st.caption("描述你的技术方案和技术效果，系统从现有国内专利中发现相近技术路线。")
        with st.container(border=True):
            st.markdown('<div class="pm-section-title">设置检索范围</div>', unsafe_allow_html=True)
            with st.form("technology_discovery_form"):
                first, second = st.columns(2)
                with first:
                    countries = st.multiselect("公开国家", ["中国"], default=["中国"])
                    patent_types = st.multiselect(
                        "专利类型",
                        ["发明申请", "发明授权", "实用新型"],
                        default=["发明申请", "发明授权", "实用新型"],
                    )
                with second:
                    publication_period = st.selectbox("公开时间", ["全部时间", "近五年", "近十年"])
                    result_limit = st.radio("检索专利数量", [10, 20, 50], index=1, horizontal=True)
                technical_means = st.text_area(
                    "技术手段",
                    placeholder="例如：通过液冷板、分流流道和相变材料对动力电池进行热管理",
                    height=120,
                    max_chars=2000,
                )
                technical_effect = st.text_area(
                    "技术效果",
                    placeholder="例如：降低电芯温差，提高散热均匀性",
                    height=100,
                    max_chars=1000,
                )
                submitted = st.form_submit_button("开始技术查新", type="primary", use_container_width=True)
            if submitted:
                st.session_state.explore_query = " ".join(part for part in (technical_means, technical_effect) if part).strip()
                st.session_state.explore_limit = result_limit
                st.session_state.explore_scope = {
                    "countries": countries,
                    "patent_types": patent_types,
                    "publication_period": publication_period,
                }

        query = st.session_state.get("explore_query", "")
        if query:
            results = search_patents(session, query=query, limit=st.session_state.get("explore_limit", 20))
            patents = [result.patent for result in results]
            scope = st.session_state.get("explore_scope", {})
            st.markdown(
                f'<div class="pm-result-head"><b>查新任务</b>　{query[:120]}<br>'
                f'<span class="pm-muted">范围：{"、".join(scope.get("countries", [])) or "中国"}　·　'
                f'类型：{"、".join(scope.get("patent_types", [])) or "全部"}　·　'
                f'返回前 {st.session_state.get("explore_limit", 20)} 件</span></div>',
                unsafe_allow_html=True,
            )
            st.caption(f"当前本地数据库找到 {len(results)} 条相关专利")
            if not results:
                st.info("当前数据库没有找到相关专利。可以先到数据管理中导入更多国内专利数据。")
            else:
                concept_rows = []
                applicant_rows = []
                for patent in patents:
                    concept_rows.extend(link.concept.name for link in patent.concepts)
                    applicant_rows.extend(link.organization.name for link in patent.organizations)
                metric_cols = st.columns(3)
                metric_cols[0].metric("相关专利", len(patents))
                metric_cols[1].metric("技术概念", len(set(concept_rows)))
                metric_cols[2].metric("主要申请人", len(set(applicant_rows)))
                left, right = st.columns(2)
                with left:
                    if concept_rows:
                        concept_df = pd.Series(concept_rows).value_counts().rename_axis("concept").reset_index(name="count")
                        st.plotly_chart(
                            px.bar(concept_df, x="count", y="concept", orientation="h", title="技术路线线索"),
                            width="stretch",
                        )
                    else:
                        st.info("当前结果还没有技术概念命中。")
                with right:
                    if applicant_rows:
                        applicant_df = pd.Series(applicant_rows).value_counts().head(10).rename_axis("applicant").reset_index(name="count")
                        st.plotly_chart(
                            px.bar(applicant_df, x="count", y="applicant", orientation="h", title="主要申请人"),
                            width="stretch",
                        )
                st.markdown('<div class="pm-section-title">相近技术专利</div>', unsafe_allow_html=True)
                for result in results[:5]:
                    render_patent_card(result)
        else:
            st.info("先填写技术手段和技术效果，系统会基于两部分内容进行技术查新。")

    elif active_page == "情报报告":
        st.title("情报报告")
        st.caption("先生成结构化报告草稿；每条结论都基于当前数据库中的专利证据。")
        query = st.text_input("报告主题", placeholder="例如：动力电池热管理技术路线")
        if query:
            results = search_patents(
                session, query=query, limit=10
            )
            if not results:
                st.warning("没有找到可用于报告的专利，请扩大关键词或补充数据。")
            else:
                patents = [result.patent for result in results]
                concepts = sorted({link.concept.name for patent in patents for link in patent.concepts})
                applicants = sorted({link.organization.name for patent in patents for link in patent.organizations})
                st.subheader(f"{query} 技术情报摘要")
                st.markdown(f"**分析范围：** 当前数据库检索到 {len(patents)} 件相关专利。")
                st.markdown(f"**技术路线线索：** {'、'.join(concepts) or '暂未命中本体概念'}。")
                st.markdown(f"**主要申请人：** {'、'.join(applicants[:10]) or '暂无'}。")
                st.subheader("代表性专利与证据")
                for result in results[:5]:
                    patent = result.patent
                    st.markdown(f"**{patent.publication_number}｜{patent.title}**")
                    st.write(patent.abstract or "暂无摘要")
                    st.caption(f"来源：{patent.source_url or '暂无'}")
                st.info("当前为结构化报告草稿。后续接入大模型后，可进一步生成自然语言分析，但不会替代这些来源证据。")
        else:
            st.info("先输入一个技术主题，系统会基于检索结果生成报告草稿。")

    elif active_page == "数据管理":
        st.title("数据管理")
        st.caption("导入前校验字段；相同公开号将更新，不重复创建。")
        if st.button("导入已核验的小批量中国专利"):
            run = import_csv(session, REAL_DATA_PATH)
            st.success(f"真实数据导入完成：新增 {run.imported_count}，更新 {run.updated_count}。")
        upload = st.file_uploader("上传专利 CSV", type=["csv"])
        if upload:
            raw = upload.getvalue()
            frame = read_csv(raw)
            errors = validate_dataframe(frame)
            if errors:
                for error in errors:
                    st.error(error)
            else:
                st.dataframe(frame.head(20), width="stretch")
                if st.button("确认导入上传文件"):
                    run = import_csv(session, raw, upload.name)
                    st.success(f"导入完成：新增 {run.imported_count}，更新 {run.updated_count}。")
        st.download_button(
            "下载 CSV 模板",
            data=Path(REAL_DATA_PATH).read_bytes(),
            file_name="patentmind_import_template.csv",
            mime="text/csv",
        )

    elif active_page == "专利检索":
        st.title("专利检索")
        left, mid, right = st.columns([2, 1, 1])
        query = left.text_input("关键词", placeholder="例如：液冷板 流道")
        applicant = mid.text_input("申请人")
        ipc = right.text_input("IPC")
        concepts = list(session.scalars(select(TechnologyConcept).order_by(TechnologyConcept.name)))
        concept_options = {"全部": "", **{item.name: item.key for item in concepts}}
        concept_label = st.selectbox("技术主题", concept_options.keys())
        results = search_patents(
            session,
            query=query,
            applicant=applicant,
            ipc=ipc,
            concept_key=concept_options[concept_label],
            limit=50,
        )
        st.caption(f"找到 {len(results)} 条结果")
        for result in results:
            render_patent_card(result)

    elif active_page == "专利详情":
        st.title("专利详情")
        patents = list_patents(session)
        if not patents:
            st.info("请先导入数据。")
        else:
            options = {f"{item.publication_number} · {item.title}": item.id for item in patents}
            selected_id = st.session_state.get("selected_patent_id", next(iter(options.values())))
            labels = list(options)
            current_index = next((i for i, label in enumerate(labels) if options[label] == selected_id), 0)
            label = st.selectbox("选择专利", labels, index=current_index)
            patent = get_patent(session, options[label])
            st.markdown(f'<div class="pm-kicker">{patent.publication_number}</div>', unsafe_allow_html=True)
            st.header(patent.title)
            meta = st.columns(4)
            meta[0].metric("公开日", str(patent.publication_date or "未知"))
            meta[1].metric("法律状态", patent.legal_status)
            meta[2].metric("同族标识", patent.family_id or "—")
            meta[3].metric("数据来源", patent.source_type)
            tab1, tab2, tab3 = st.tabs(["内容与主体", "技术概念证据", "引用关系"])
            with tab1:
                st.subheader("摘要")
                st.write(patent.abstract)
                st.subheader("权利要求节选")
                st.write(patent.claims or "暂无")
                st.subheader("说明书全文")
                st.text_area(
                    "说明书",
                    getattr(patent, "description", "") or "暂无",
                    height=420,
                    label_visibility="collapsed",
                )
                fulltext_file = getattr(patent, "fulltext_file", "")
                if fulltext_file:
                    pdf_path = PROJECT_ROOT / fulltext_file
                    if pdf_path.exists():
                        st.download_button(
                            "打开原始 PDF",
                            data=pdf_path.read_bytes(),
                            file_name=pdf_path.name,
                            mime="application/pdf",
                            key=f"pdf_{patent.id}",
                        )
                    else:
                        st.warning("原始 PDF 文件暂未找到。")
                st.write("**申请人：**", names(patent.organizations, "organization"))
                st.write("**发明人：**", names(patent.inventors, "inventor"))
                st.write("**IPC：**", "、".join(link.classification.code for link in patent.classifications) or "—")
            with tab2:
                if patent.concepts:
                    for link in patent.concepts:
                        st.markdown(f"**{link.concept.name}** · `{link.concept.key}`")
                        st.caption(f"命中证据：{link.evidence}")
                else:
                    st.info("当前本体词表未命中技术概念。")
            with tab3:
                outgoing = [item.cited_patent.publication_number for item in patent.outgoing_citations]
                incoming = [item.citing_patent.publication_number for item in patent.incoming_citations]
                st.write("**引用：**", "、".join(outgoing) or "—")
                st.write("**被引用：**", "、".join(incoming) or "—")
                if fulltext_file:
                    st.caption(f"本地全文附件：{fulltext_file}")

    elif active_page == "关系图谱":
        st.title("关系图谱")
        st.caption("展示专利、申请人和技术概念的局部关系；引用边仅在当前子图中显示。")
        patents = list_patents(session, limit=30)
        st.plotly_chart(graph_figure(patents), width="stretch")


