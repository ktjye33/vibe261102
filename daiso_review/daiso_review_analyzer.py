"""다이소몰 상품 리뷰 감성 분석기 (PyQt6 GUI).

다이소몰 상품 페이지 주소를 넣으면 리뷰를 수집(기본 300개)하고, Pandas로
긍정 · 부정 · 중립을 분석해 matplotlib 파이 차트로 보여준다.

다이소몰 상품 페이지는 자바스크립트(Nuxt)로 리뷰를 그리기 때문에 HTML에는 리뷰가 없다.
그래서 페이지가 내부적으로 호출하는 리뷰 JSON API(fapi.daisomall.co.kr/pd/pds/revw/selRevwList)를
페이지 번호(currentPage)로 넘겨가며 가져온다.

다이소몰 리뷰에는 별점(1~5)이 있으므로 감성은 세 가지 기준 중 하나로 판정한다.
  - 별점 + 텍스트: 별점 점수(5점 +2 … 1점 -2)와 감성 사전 점수를 더한 값 (기본)
  - 별점만:       4~5점 긍정, 3점 중립, 1~2점 부정
  - 텍스트만:     한국어 감성 사전(긍정/부정 표현)으로 매긴 점수

사용:
    python daiso_review/daiso_review_analyzer.py
"""
import html
import os
import re
import sys
import time

import matplotlib
import pandas as pd
import requests
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.figure import Figure
from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QColor, QIcon
from PyQt6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QFileDialog, QFrame, QGraphicsDropShadowEffect,
    QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow, QMessageBox,
    QProgressBar, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget,
    QVBoxLayout, QWidget,
)

matplotlib.rcParams["font.family"] = "Malgun Gothic"   # 한글 폰트 (Windows)
matplotlib.rcParams["axes.unicode_minus"] = False

DEFAULT_URL = "https://www.daisomall.co.kr/pd/pdr/SCR_PDR_0001?pdNo=1082357"
REVIEWS_API = "https://fapi.daisomall.co.kr/pd/pds/revw/selRevwList"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
    "Accept-Language": "ko-KR,ko;q=0.9",
    "Content-Type": "application/json",
    "Origin": "https://www.daisomall.co.kr",
    "Referer": "https://www.daisomall.co.kr/",
}
PAGE_SIZE = 50        # 한 번에 받는 리뷰 수
REQUEST_DELAY = 0.3   # 서버 부담을 줄이려고 요청 사이에 쉬는 시간(초)
SORT_TYPES = {"최신순": "LAT", "추천순": "RCM", "별점높은순": "HSTAR", "별점낮은순": "RSTAR"}
CRITERIA = ["별점 + 텍스트", "별점만", "텍스트만"]
STAR_SCORE = {5: 2, 4: 1, 3: 0, 2: -1, 1: -2}

# ---------------------------------------------------------------- 감성 사전
# 위에서부터 차례로 찾고, 찾은 부분은 지워서 아래 단계에서 다시 세지 않는다.
# (예: "마음에 들지 않아요"를 부정으로 센 뒤 "마음에 들"이 긍정으로 또 잡히지 않게)
# 정규식 → 화면에 보일 키워드
NEGATED_POSITIVE = {   # 긍정 단어가 들어있지만 부정인 표현
    r"안\s*좋": "안 좋음", r"좋지\s*(않|않았|않네|못)": "좋지 않음",
    r"별로": "별로", r"그닥|그다지": "그닥", r"글쎄": "글쎄",
    r"(마음|맘)\s*에?\s*(안\s*들|들지\s*않)": "마음에 안 듦",
    r"만족\s*(못|스럽지\s*않)|불만": "불만족", r"추천\s*(안|하지\s*않|은\s*안|못)|비추": "비추천",
    r"재구매\s*(안|는\s*안|하지\s*않|의사\s*없|없)|안\s*살\s*(것|듯|거)": "재구매 안 함",
    r"다시는|두\s*번\s*다시": "다시는 안 삼",
    r"(이쁘|예쁘)지\s*(않|않아|않네)|안\s*(이쁘|예쁘)": "안 예쁨",
    r"발색\s*(이|은|도)?\s*(안|잘\s*안)|발색\s*(이|은)?\s*(별로|약|없)": "발색 약함",
    r"촉촉하지\s*(않|않아)|안\s*촉촉": "안 촉촉함",
}
NEGATED_NEGATIVE = {   # 부정 단어가 들어있지만 긍정인 표현
    r"건조하지\s*않|안\s*건조": "안 건조함", r"뭉치지\s*않|안\s*뭉": "안 뭉침",
    r"나쁘지\s*않": "나쁘지 않음", r"끈적(이|거리)?지\s*않|안\s*끈적": "안 끈적임",
    r"부담스럽지\s*않|부담\s*(없|안)": "부담 없음", r"후회\W*(가|는|도)?\W*(없|안)": "후회 없음",
    r"아쉬운\s*(점|게)\s*없|아쉬움\s*없": "아쉬움 없음",
    r"(냄새|향)\s*(도|가|는)?\s*(안\s*나|없|거슬리지\s*않)": "향 거슬림 없음",
    r"(각질|입술\s*주름)\s*(도|이|은)?\s*(안|없|부각\s*안)": "각질 부각 없음",
    r"(묻어\s*나|묻어나)지\s*않|안\s*묻": "안 묻어남", r"비싸지\s*않|안\s*비싸": "안 비쌈",
}
POSITIVE = {
    r"좋아|좋네|좋습|좋음|좋았|좋고|좋은|좋을|좋다": "좋음", r"촉촉": "촉촉함",
    r"(이쁘|예쁘|이뻐|예뻐|이쁜|예쁜|이뻐요|예뻐요)": "예쁨",
    r"발색\s*(이|도|은)?\s*(좋|잘|굿|최고|짱)|발색력": "발색 좋음",
    r"(마음|맘)\s*에?\s*(들|듦|쏙)": "마음에 듦", r"만족": "만족", r"추천": "추천", r"괜찮": "괜찮음",
    r"재구매|또\s*(사|구매|주문)|쟁여|쟁이|색깔별로|색상별로|여러\s*개": "재구매",
    r"부드럽|부드러|부들|매끄럽|슥슥|잘\s*발려": "부드러움", r"자연스럽|자연스러|데일리": "자연스러움",
    r"지속력\s*(이|도)?\s*(좋|괜찮|오래|길)|오래\s*(가|감|유지)": "지속력 좋음",
    r"저렴|가성비|착한\s*가격|싸게|이\s*가격|가격\s*(대비|에)": "가성비", r"최고|대박|짱|강추|인생": "최고",
    r"사랑|최애|애정|애용|필수템": "애용", r"편하|편리|간편|휴대": "편리함",
    r"향\s*(이|도|은)?\s*(좋|은은|달달|상큼|향긋)": "향 좋음", r"훌륭|굿|good|좋아요": "훌륭함",
    r"생기|화사|맑|은은": "생기 있음", r"감사|고마": "감사", r"기대\s*이상": "기대 이상",
}
NEGATIVE = {
    r"무르|물러|흐물|녹(은|아|아서)|단단하지\s*않": "무름", r"뭉치|뭉쳐|뭉개|뭉게|몽게|뭉침|뭉저|떡지": "뭉침", r"부러|부서|무너|깨져|깨짐": "부러짐",
    r"밀리|밀림|밀려": "밀림", r"건조|각질|갈라|주름\s*(부각|끼)|끼임|끼어": "건조·각질",
    r"촌스럽|촌스러|안\s*어울": "안 어울림", r"(냄새|향)\s*(이|가|은|는|도)?\s*(너무\s*|넘\s*|좀\s*)?(강|독|역|별로|싫|이상|묘|싸구려)|싸구려|역해|썩은": "향 불호",
    r"실망": "실망", r"아쉽|아쉬[워운웠]": "아쉬움", r"불편": "불편함", r"후회": "후회",
    r"속았|속앗|낚|바이럴|광고": "광고에 속음", r"금방\s*(지워|사라|날아)|지속력\s*(이|은)?\s*(없|약|짧|별로)": "지속력 약함",
    r"번들|끈적": "끈적임", r"묻어\s*나|묻어나|묻음": "묻어남", r"최악": "최악",
    r"이상해|이상하|이상한": "이상함", r"불량|하자|파손|찌그러": "불량·파손", r"비싸|비쌈": "비쌈",
    r"그저\s*그|평범|쏘쏘|애매": "평범함", r"ㅠ|ㅜ": "ㅠㅠ",
}
COMPILED = [
    (re.compile(p, re.IGNORECASE), word, sign)
    for table, sign in ((NEGATED_POSITIVE, -1), (NEGATED_NEGATIVE, +1), (POSITIVE, +1), (NEGATIVE, -1))
    for p, word in table.items()
]
SENTIMENTS = ["긍정", "부정", "중립"]

# 다른 분석기들과 같은 노랑 톤 UI 팔레트
COLORS = {
    "bg": "#FFF9EE",
    "surface": "#FFFFFF",
    "surface_alt": "#FFFBF1",
    "border": "#F3E3BF",
    "primary": "#FFC233",
    "primary_light": "#FFD84D",
    "primary_dark": "#FFA41B",
    "accent": "#E8890C",
    "selection": "#FFE59A",
    "text": "#3B2A12",
    "muted": "#8A6A3F",
    "disabled": "#C9B99A",
    "positive": "#2E9E5B",
    "negative": "#D6342C",
    "neutral": "#C9B99A",
}
SENTIMENT_COLORS = {"긍정": COLORS["positive"], "부정": COLORS["negative"], "중립": COLORS["neutral"]}

STYLESHEET = """
QMainWindow, QWidget#root {{ background: {bg}; }}
QWidget {{ color: {text}; font-family: "Malgun Gothic"; }}

QFrame#header {{
    border-radius: 20px;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 {primary_light}, stop:0.55 {primary}, stop:1 {primary_dark});
}}
QLabel#logo {{
    background: {surface}; color: {primary_dark};
    border-radius: 24px; font-size: 16px; font-weight: 800;
}}
QLabel#appTitle {{ font-size: 22px; font-weight: 800; background: transparent; }}
QLabel#appSubtitle {{ font-size: 13px; color: #6B4A16; background: transparent; }}

QFrame[class="card"] {{ background: {surface}; border: 1px solid {border}; border-radius: 16px; }}
QLabel[class="fieldLabel"] {{ color: {muted}; font-weight: 600; background: transparent; }}
QLabel[class="statLabel"] {{ color: {muted}; font-size: 12px; background: transparent; }}
QLabel[class="statValue"] {{ font-size: 20px; font-weight: 800; background: transparent; }}
QLabel[class="statSub"] {{ color: {muted}; font-size: 11px; background: transparent; }}

QLineEdit, QSpinBox, QComboBox {{
    background: {surface_alt}; border: 1px solid {border}; border-radius: 10px;
    padding: 8px 12px; font-size: 13px;
    selection-background-color: {selection}; selection-color: {text};
}}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {{ border-color: {primary}; background: {surface}; }}

QPushButton {{
    background: {surface}; border: 1px solid #F0D9A8; border-radius: 10px;
    padding: 8px 16px; font-size: 13px; font-weight: 600; color: #5A4220;
}}
QPushButton:hover {{ background: #FFF6DC; border-color: {primary}; }}
QPushButton:pressed {{ background: #FFEDB8; }}
QPushButton:disabled {{ background: #FBF6EA; border-color: #F1E8D4; color: {disabled}; }}
QPushButton#primary {{
    border: none; font-weight: 800; padding: 9px 26px;
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {primary_light}, stop:1 {primary});
}}
QPushButton#primary:hover {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {primary}, stop:1 {primary_dark});
}}
QProgressBar {{
    background: {surface_alt}; border: 1px solid {border}; border-radius: 6px;
    height: 12px; text-align: center; font-size: 11px;
}}
QProgressBar::chunk {{ background: {primary}; border-radius: 5px; }}

QTabWidget::pane {{ border: none; }}
QTabBar::tab {{
    background: transparent; color: {muted}; padding: 8px 18px; margin-right: 4px;
    font-size: 14px; font-weight: 700; border: none; border-bottom: 3px solid transparent;
}}
QTabBar::tab:selected {{ color: {text}; border-bottom-color: {primary}; }}
QTabBar::tab:hover:!selected {{ color: {accent}; }}

QTableWidget {{
    background: {surface}; alternate-background-color: {surface_alt}; border: none;
    gridline-color: transparent; font-size: 13px; outline: 0;
    selection-background-color: {selection}; selection-color: {text};
}}
QTableWidget::item {{ padding: 0 10px; border-bottom: 1px solid #FBF0D8; }}
QHeaderView::section {{
    background: #FFF4D6; color: {muted}; font-weight: 700;
    padding: 8px 10px; border: none; border-bottom: 2px solid {primary};
}}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 4px 2px; }}
QScrollBar::handle:vertical {{ background: #F5D58A; border-radius: 3px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QStatusBar {{ background: #FFF3D6; color: {muted}; border-top: 1px solid {border}; padding: 4px 12px; }}
""".format(**COLORS)


# ---------------------------------------------------------------- 수집

def parse_pd_no(text):
    """상품 주소(또는 상품번호)에서 상품번호(pdNo)를 꺼낸다."""
    text = text.strip()
    match = re.search(r"[?&]pdNo=(\w+)", text) or re.fullmatch(r"(O?\d+)", text)
    if not match:
        raise ValueError("다이소몰 상품 주소(…?pdNo=숫자) 또는 상품번호를 입력하세요.")
    return match.group(1)


def fetch_page(pd_no, page, size, sort_cond):
    body = {
        "pdNo": pd_no, "pageSize": size, "currentPage": page, "filter": "ALL",
        "sortCond": sort_cond, "useCommonPaging": False, "cttsOnlyYn": "N", "onldPdNoList": [],
    }
    resp = requests.post(REVIEWS_API, json=body, headers=HEADERS, timeout=10)
    resp.raise_for_status()
    payload = resp.json()
    if not payload.get("success", True):
        raise RuntimeError(payload.get("message") or "리뷰 API가 실패를 돌려줬습니다.")
    data = payload.get("data") or {}
    pd_data = data.get("pdData") or [{}]
    return data.get("pdRevwList") or [], pd_data[0].get("exhPdNm") or ""


def fetch_reviews(pd_no, limit, sort_cond, progress=None):
    """리뷰 API를 페이지 번호로 넘겨가며 limit개까지 모은다. (리뷰 목록, 전체 리뷰 수, 상품명)"""
    reviews, total, name, page = [], 0, "", 1
    while len(reviews) < limit:
        rows, name = fetch_page(pd_no, page, PAGE_SIZE, sort_cond)
        if not rows:
            break
        total = rows[0].get("totalCnt") or total
        reviews.extend(rows)
        if progress:
            progress(min(len(reviews), limit))
        if len(reviews) >= total or len(rows) < PAGE_SIZE:
            break
        page += 1
        time.sleep(REQUEST_DELAY)
    return reviews[:limit], total, name


def clean_text(text):
    """API가 주는 리뷰 본문은 HTML 이스케이프돼 있다 (&lt;br&gt; 등)."""
    text = html.unescape(text or "")
    return re.sub(r"<br\s*/?>", " ", text, flags=re.IGNORECASE).strip()


def reviews_to_frame(reviews):
    rows = []
    for r in reviews:
        row = {
            "리뷰번호": r["revwMngNo"],
            "작성일": r.get("revwRgDtm"),
            "작성자": r.get("mbEid", ""),
            "별점": int(r.get("stscVal") or 0),
            "재구매": "Y" if r.get("reOrdYn") == "Y" else "",
            "옵션": r.get("optCn") or "",
            "리뷰": clean_text(r.get("revwCn")),
            "사진": len(r.get("ctts") or []),
        }
        for a in r.get("attrs") or []:   # 보습력 · 향 · 발색 정도 같은 선택형 평가
            row[f"속성:{a['revwIemNm']}"] = a.get("chocAns")
        rows.append(row)
    df = pd.DataFrame(rows)
    if not df.empty:
        df["작성일"] = pd.to_datetime(df["작성일"])
    return df


# ---------------------------------------------------------------- 분석

def score_text(text):
    """감성 사전으로 (점수, 긍정 키워드, 부정 키워드)를 구한다."""
    text = re.sub(r"\s+", " ", text)
    pos, neg = [], []
    for pattern, word, sign in COMPILED:
        hits = pattern.findall(text)
        if hits:
            (pos if sign > 0 else neg).extend([word] * len(hits))
            text = pattern.sub(" ", text)
    return len(pos) - len(neg), pos, neg


def to_sentiment(score):
    return pd.cut(score, [-float("inf"), -1, 0, float("inf")], labels=["부정", "중립", "긍정"]).astype(str)


def analyze(df: pd.DataFrame, criterion: str) -> dict:
    df = df.drop_duplicates("리뷰번호").copy()
    if criterion == "텍스트만":   # 글 없이 별점만 남긴 리뷰는 텍스트로 판정할 수 없다
        df = df[df["리뷰"].str.len() > 0]
    scored = df["리뷰"].apply(score_text)
    df["텍스트점수"] = scored.str[0]
    df["긍정 키워드"] = scored.str[1]
    df["부정 키워드"] = scored.str[2]
    df["별점점수"] = df["별점"].map(STAR_SCORE).fillna(0).astype(int)
    df["점수"] = {
        "별점 + 텍스트": df["별점점수"] + df["텍스트점수"],
        "별점만": df["별점점수"],
        "텍스트만": df["텍스트점수"],
    }[criterion]
    df["감성"] = to_sentiment(df["점수"])
    df["텍스트 감성"] = to_sentiment(df["텍스트점수"])
    df["글자수"] = df["리뷰"].str.len()

    counts = df["감성"].value_counts().reindex(SENTIMENTS, fill_value=0)
    ratio = (counts / counts.sum() * 100).round(1)
    by_sentiment = df.groupby("감성").agg(
        리뷰수=("리뷰", "size"), 평균별점=("별점", "mean"), 평균글자수=("글자수", "mean"),
        평균점수=("점수", "mean"), 재구매=("재구매", lambda s: (s == "Y").sum()),
        사진리뷰=("사진", lambda s: (s > 0).sum()),
    ).reindex(SENTIMENTS).fillna(0).round(2)
    by_sentiment["비율(%)"] = ratio

    # 별점과 텍스트 감성이 얼마나 일치하는지 (예: 별점 5점인데 글은 불만인 리뷰)
    star_cross = (pd.crosstab(df["별점"], df["텍스트 감성"])
                    .reindex(index=[5, 4, 3, 2, 1], columns=SENTIMENTS, fill_value=0))
    star_cross["합계"] = star_cross.sum(axis=1)

    attr_cols = [c for c in df.columns if c.startswith("속성:")]
    attrs = {
        c.removeprefix("속성:"): df[c].dropna().value_counts()
        for c in attr_cols if df[c].notna().any()
    }

    def top_keywords(col, n=10):
        words = df[col].explode().dropna()
        return words.value_counts().head(n).rename_axis("키워드").rename("등장 횟수")

    daily = (df.assign(날짜=df["작성일"].dt.date)
               .pivot_table(index="날짜", columns="감성", values="리뷰번호", aggfunc="count", fill_value=0)
               .reindex(columns=SENTIMENTS, fill_value=0))

    polar = counts["긍정"] + counts["부정"]
    return {
        "data": df,
        "criterion": criterion,
        "counts": counts,
        "by_sentiment": by_sentiment,
        "star_counts": df["별점"].value_counts().reindex([5, 4, 3, 2, 1], fill_value=0),
        "star_cross": star_cross,
        "attrs": attrs,
        "pos_keywords": top_keywords("긍정 키워드"),
        "neg_keywords": top_keywords("부정 키워드"),
        "daily": daily,
        "summary": {
            "total": len(df),
            "pos_share": counts["긍정"] / polar * 100 if polar else 0,
            "avg_star": df["별점"].mean(),
            "period": (df["작성일"].min(), df["작성일"].max()),
            "avg_len": df["글자수"].mean(),
            "star_only": (df["글자수"] == 0).sum(),
        },
    }


# ---------------------------------------------------------------- 그래프

def style_axis(ax):
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.spines["left"].set_color(COLORS["border"])
    ax.spines["bottom"].set_color(COLORS["border"])
    ax.tick_params(colors=COLORS["muted"])


def draw_pie(fig, result, include_neutral, product_name=""):
    fig.clear()
    counts = result["counts"]
    if not include_neutral:
        counts = counts.drop("중립")
    counts = counts[counts > 0]
    ax = fig.add_subplot(111)
    if counts.empty:
        ax.text(0.5, 0.5, "분석할 리뷰가 없습니다", ha="center", va="center")
        ax.axis("off")
        return
    wedges, _, _ = ax.pie(
        counts.values, labels=None, colors=[SENTIMENT_COLORS[k] for k in counts.index],
        startangle=90, counterclock=False, explode=[0.03] * len(counts),
        wedgeprops={"edgecolor": COLORS["surface"], "linewidth": 2, "width": 0.55},
        autopct=lambda p: f"{p:.1f}%\n({round(p * counts.sum() / 100):,}개)" if p >= 5 else "",
        pctdistance=0.72, textprops={"fontsize": 11, "color": "white", "weight": "bold"},
    )
    ax.text(0, 0.06, f"{counts.sum():,}", ha="center", va="center", fontsize=22, weight="bold",
            color=COLORS["text"])
    ax.text(0, -0.14, "개 리뷰", ha="center", va="center", fontsize=11, color=COLORS["muted"])
    ax.legend(wedges, [f"{k}  {v:,}개" for k, v in counts.items()], loc="center left",
              bbox_to_anchor=(1.0, 0.5), frameon=False, fontsize=11)
    scope = "긍정 · 부정 · 중립" if include_neutral else "긍정 · 부정 (중립 제외)"
    ax.set_title(f"다이소몰 리뷰 감성 분석 — {scope}\n판정 기준: {result['criterion']}",
                 fontsize=14, weight="bold", color=COLORS["text"])
    if product_name:
        fig.text(0.5, 0.02, product_name, ha="center", fontsize=10, color=COLORS["muted"])
    ax.axis("equal")


def draw_keywords(fig, result):
    fig.clear()
    axes = fig.subplots(1, 2)
    for ax, key, title, color in (
        (axes[0], "pos_keywords", "긍정 키워드 TOP 10", COLORS["positive"]),
        (axes[1], "neg_keywords", "부정 키워드 TOP 10", COLORS["negative"]),
    ):
        s = result[key].iloc[::-1]
        ax.set_title(title, fontsize=12, weight="bold", color=COLORS["text"], loc="left")
        style_axis(ax)
        if s.empty:
            ax.text(0.5, 0.5, "해당 키워드 없음", ha="center", va="center", transform=ax.transAxes)
            continue
        bars = ax.barh(s.index, s.values, color=color, height=0.6)
        ax.bar_label(bars, padding=3, fontsize=9, color=COLORS["text"])
        ax.margins(x=0.15)


def draw_stars(fig, result):
    """왼쪽: 별점 분포, 오른쪽: 선택형 평가(보습력 · 향 등) 응답 비율."""
    fig.clear()
    attrs = result["attrs"]
    axes = fig.subplots(1, 2, gridspec_kw={"width_ratios": [1, 1.4]}) if attrs else [fig.add_subplot(111)]

    ax = axes[0]
    stars = result["star_counts"]
    star_colors = [COLORS["positive"], "#7BC47F", COLORS["neutral"], "#F08A5D", COLORS["negative"]]
    bars = ax.barh([f"{s}점" for s in stars.index][::-1], stars.values[::-1], color=star_colors[::-1], height=0.6)
    ax.bar_label(bars, labels=[f"{v:,}개 ({v / stars.sum():.0%})" for v in stars.values[::-1]],
                 padding=3, fontsize=9, color=COLORS["text"])
    ax.set_title(f"별점 분포 (평균 {result['summary']['avg_star']:.2f}점)", fontsize=12, weight="bold",
                 color=COLORS["text"], loc="left")
    ax.margins(x=0.3)
    style_axis(ax)

    if not attrs:
        return
    ax = axes[1]
    names = list(attrs)[::-1]
    palette = ["#2E9E5B", "#8CCB8F", "#F5D58A", "#F08A5D", "#D6342C", "#B79B6B"]
    for y, name in enumerate(names):
        share = attrs[name] / attrs[name].sum() * 100
        left = 0
        for i, (answer, pct) in enumerate(share.items()):
            ax.barh(y, pct, left=left, color=palette[i % len(palette)], height=0.6,
                    edgecolor=COLORS["surface"])
            if pct >= 8:
                ax.text(left + pct / 2, y, f"{answer}\n{pct:.0f}%", ha="center", va="center",
                        fontsize=8, color=COLORS["text"])
            left += pct
    ax.set_yticks(range(len(names)), names)
    ax.set_xlim(0, 100)
    ax.set_xlabel("응답 비율 (%)", color=COLORS["muted"])
    ax.set_title("선택형 평가 응답", fontsize=12, weight="bold", color=COLORS["text"], loc="left")
    style_axis(ax)


# ---------------------------------------------------------------- 위젯 도우미

def make_card(shadow=False):
    card = QFrame()
    card.setProperty("class", "card")
    if shadow:
        effect = QGraphicsDropShadowEffect(card)
        effect.setBlurRadius(28)
        effect.setOffset(0, 6)
        effect.setColor(QColor(214, 150, 30, 38))
        card.setGraphicsEffect(effect)
    return card


def make_label(text, css_class):
    label = QLabel(text)
    label.setProperty("class", css_class)
    return label


def make_table():
    table = QTableWidget()
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setAlternatingRowColors(True)
    table.setShowGrid(False)
    table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(34)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    return table


def fill_table(table, frame, stretch_col=None):
    """DataFrame을 표에 채운다. '감성' 열은 색으로 구분한다."""
    table.clear()
    table.setRowCount(len(frame))
    table.setColumnCount(len(frame.columns))
    table.setHorizontalHeaderLabels([str(c) for c in frame.columns])
    for r, row in enumerate(frame.itertuples(index=False)):
        for c, (col, value) in enumerate(zip(frame.columns, row)):
            if isinstance(value, float):
                text = f"{value:,.2f}"
            elif isinstance(value, list):
                text = ", ".join(dict.fromkeys(value))   # 같은 키워드는 한 번만
            elif isinstance(value, pd.Timestamp):
                text = value.strftime("%Y-%m-%d")
            else:
                text = str(value).replace("\n", " ")
            item = QTableWidgetItem(text)
            if col == "리뷰":
                item.setToolTip(text)
                item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            elif isinstance(value, (int, float)) and col != "별점":
                item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            else:
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            if col in ("감성", "텍스트 감성") and value in SENTIMENT_COLORS:
                item.setForeground(QColor(SENTIMENT_COLORS[value]))
            if col == "별점":
                item.setText("★" * int(value) + "☆" * (5 - int(value)))
            table.setItem(r, c, item)
    if stretch_col is not None:
        table.setWordWrap(False)
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(list(frame.columns).index(stretch_col), QHeaderView.ResizeMode.Stretch)
        for c, col in enumerate(frame.columns):
            if col.endswith("키워드"):   # 키워드가 길면 리뷰 칸이 좁아지므로 폭을 고정 (툴팁으로 전체 확인)
                header.setSectionResizeMode(c, QHeaderView.ResizeMode.Interactive)
                table.setColumnWidth(c, 180)
                for r in range(table.rowCount()):
                    table.item(r, c).setToolTip(table.item(r, c).text())


class ChartPanel(QWidget):
    """matplotlib 캔버스 + 확대/이동 툴바."""

    def __init__(self, figsize):
        super().__init__()
        self.figure = Figure(figsize=figsize, facecolor=COLORS["surface"], layout="constrained")
        self.canvas = FigureCanvasQTAgg(self.figure)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addWidget(NavigationToolbar2QT(self.canvas, self))
        layout.addWidget(self.canvas, 1)


class CrawlWorker(QThread):
    """리뷰 수집은 시간이 걸리므로 UI가 멈추지 않게 별도 스레드에서 한다."""
    progress = pyqtSignal(int)
    finished_ok = pyqtSignal(object, int, str)
    failed = pyqtSignal(str)

    def __init__(self, pd_no, limit, sort_cond):
        super().__init__()
        self.pd_no, self.limit, self.sort_cond = pd_no, limit, sort_cond

    def run(self):
        try:
            reviews, total, name = fetch_reviews(self.pd_no, self.limit, self.sort_cond, self.progress.emit)
            self.finished_ok.emit(reviews_to_frame(reviews), total, name)
        except requests.RequestException as e:
            self.failed.emit(f"네트워크 오류: {e}")
        except Exception as e:
            self.failed.emit(f"{type(e).__name__}: {e}")


# ---------------------------------------------------------------- 메인 창

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("다이소몰 리뷰 감성 분석기")
        self.resize(1320, 900)
        self.setMinimumSize(1050, 720)
        self.raw = None          # 수집한 원본 DataFrame (판정 기준을 바꾸면 다시 분석)
        self.result = None
        self.product_name = ""
        self.worker = None

        root = QVBoxLayout()
        root.setContentsMargins(24, 20, 24, 16)
        root.setSpacing(16)
        root.addWidget(self.build_header())
        root.addWidget(self.build_control_card())
        root.addWidget(self.build_summary_card())
        root.addWidget(self.build_tabs_card(), 1)

        central = QWidget()
        central.setObjectName("root")
        central.setLayout(root)
        self.setCentralWidget(central)
        self.statusBar().showMessage("다이소몰 상품 주소를 넣고 [리뷰 수집 · 분석]을 누르세요.")

    def build_header(self):
        header = QFrame()
        header.setObjectName("header")
        header.setFixedHeight(90)

        logo = QLabel("리뷰")
        logo.setObjectName("logo")
        logo.setFixedSize(48, 48)
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)

        title = QLabel("다이소몰 리뷰 감성 분석기")
        title.setObjectName("appTitle")
        subtitle = QLabel("다이소몰 상품 리뷰를 수집하고 Pandas로 긍정 · 부정 의견을 분석해 파이 차트로 보여줍니다")
        subtitle.setObjectName("appSubtitle")
        titles = QVBoxLayout()
        titles.setSpacing(4)
        titles.addStretch()
        titles.addWidget(title)
        titles.addWidget(subtitle)
        titles.addStretch()

        layout = QHBoxLayout(header)
        layout.setContentsMargins(26, 0, 26, 0)
        layout.setSpacing(16)
        layout.addWidget(logo)
        layout.addLayout(titles)
        layout.addStretch()
        return header

    def build_control_card(self):
        self.url_edit = QLineEdit(DEFAULT_URL)
        self.url_edit.setPlaceholderText("https://www.daisomall.co.kr/pd/pdr/SCR_PDR_0001?pdNo=상품번호")
        self.url_edit.returnPressed.connect(self.start_crawl)

        self.count_spin = QSpinBox()
        self.count_spin.setRange(10, 3000)
        self.count_spin.setSingleStep(50)
        self.count_spin.setValue(300)
        self.count_spin.setSuffix(" 개")
        self.count_spin.setFixedWidth(120)
        self.sort_combo = QComboBox()
        self.sort_combo.addItems(SORT_TYPES)
        self.sort_combo.setFixedWidth(130)
        self.criterion_combo = QComboBox()
        self.criterion_combo.addItems(CRITERIA)
        self.criterion_combo.setFixedWidth(150)
        self.criterion_combo.setToolTip(
            "별점 + 텍스트: 별점 점수(5점 +2 … 1점 -2)와 감성 사전 점수의 합\n"
            "별점만: 4~5점 긍정 · 3점 중립 · 1~2점 부정\n"
            "텍스트만: 리뷰 글의 긍정/부정 표현 개수 차이"
        )
        self.criterion_combo.currentIndexChanged.connect(self.reanalyze)
        self.neutral_combo = QComboBox()
        self.neutral_combo.addItems(["중립 포함", "중립 제외"])
        self.neutral_combo.setFixedWidth(120)
        self.neutral_combo.currentIndexChanged.connect(self.redraw_charts)

        self.run_btn = QPushButton("리뷰 수집 · 분석")
        self.run_btn.setObjectName("primary")
        self.run_btn.clicked.connect(self.start_crawl)
        self.save_img_btn = QPushButton("그래프 저장")
        self.save_img_btn.setToolTip("지금 보고 있는 탭의 그래프를 PNG로 저장합니다")
        self.save_img_btn.clicked.connect(self.save_image)
        self.save_xlsx_btn = QPushButton("분석 결과 저장")
        self.save_xlsx_btn.setToolTip("리뷰 원문 · 감성 판정 · 분석 표를 엑셀 파일(시트별)로 저장합니다")
        self.save_xlsx_btn.clicked.connect(self.save_xlsx)
        for btn in (self.run_btn, self.save_img_btn, self.save_xlsx_btn):
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_img_btn.setEnabled(False)
        self.save_xlsx_btn.setEnabled(False)

        self.progress = QProgressBar()
        self.progress.setVisible(False)

        card = make_card(shadow=True)
        grid = QGridLayout(card)
        grid.setContentsMargins(20, 14, 20, 14)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)
        grid.addWidget(make_label("상품 주소", "fieldLabel"), 0, 0)
        grid.addWidget(self.url_edit, 0, 1, 1, 9)

        grid.addWidget(make_label("수집 개수", "fieldLabel"), 1, 0)
        grid.addWidget(self.count_spin, 1, 1)
        grid.addWidget(make_label("정렬", "fieldLabel"), 1, 2)
        grid.addWidget(self.sort_combo, 1, 3)
        grid.addWidget(make_label("판정 기준", "fieldLabel"), 1, 4)
        grid.addWidget(self.criterion_combo, 1, 5)
        grid.addWidget(make_label("차트", "fieldLabel"), 1, 6)
        grid.addWidget(self.neutral_combo, 1, 7)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addWidget(self.progress, 1)
        buttons.addWidget(self.run_btn)
        buttons.addWidget(self.save_img_btn)
        buttons.addWidget(self.save_xlsx_btn)
        grid.addLayout(buttons, 1, 8, 1, 2)
        grid.setColumnStretch(8, 1)
        return card

    def build_summary_card(self):
        tiles = [
            ("total", "분석한 리뷰"), ("pos", "긍정"), ("neg", "부정"), ("neu", "중립"),
            ("share", "긍정 비율 (중립 제외)"), ("star", "평균 별점"), ("period", "리뷰 기간"),
        ]
        self.stat_values, self.stat_subs = {}, {}
        card = make_card()
        layout = QHBoxLayout(card)
        layout.setContentsMargins(22, 14, 22, 14)
        for i, (key, title) in enumerate(tiles):
            if i:
                divider = QFrame()
                divider.setFixedWidth(1)
                divider.setStyleSheet(f"background: {COLORS['border']};")
                layout.addWidget(divider)
            box = QVBoxLayout()
            box.setSpacing(2)
            value, sub = make_label("—", "statValue"), make_label("", "statSub")
            box.addWidget(make_label(title, "statLabel"))
            box.addWidget(value)
            box.addWidget(sub)
            self.stat_values[key], self.stat_subs[key] = value, sub
            layout.addLayout(box, 1)
        return card

    def build_tabs_card(self):
        self.pie_panel = ChartPanel((10, 6))
        self.keyword_panel = ChartPanel((12, 6))
        self.star_panel = ChartPanel((12, 6))
        self.review_table = make_table()
        self.stats_table = make_table()
        self.cross_table = make_table()
        self.daily_table = make_table()

        self.tabs = QTabWidget()
        self.tabs.addTab(self.pie_panel, "감성 파이 차트")
        self.tabs.addTab(self.keyword_panel, "키워드 TOP 10")
        self.tabs.addTab(self.star_panel, "별점 · 평가 항목")
        self.tabs.addTab(self.review_table, "리뷰 목록")
        self.tabs.addTab(self.stats_table, "감성별 통계")
        self.tabs.addTab(self.cross_table, "별점 × 텍스트 감성")
        self.tabs.addTab(self.daily_table, "날짜별 리뷰")
        self.tabs.currentChanged.connect(self.update_buttons)

        card = make_card()
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 10, 14, 14)
        layout.addWidget(self.tabs)
        return card

    # ------------------------------------------------------------ 동작

    def start_crawl(self):
        if self.worker and self.worker.isRunning():
            return
        try:
            pd_no = parse_pd_no(self.url_edit.text())
        except ValueError as e:
            QMessageBox.warning(self, "주소 확인", str(e))
            return
        limit = self.count_spin.value()
        self.progress.setRange(0, limit)
        self.progress.setValue(0)
        self.progress.setFormat(f"%v / {limit}개")
        self.progress.setVisible(True)
        self.run_btn.setEnabled(False)
        self.statusBar().showMessage(f"상품 {pd_no}의 리뷰를 수집하는 중…")

        self.worker = CrawlWorker(pd_no, limit, SORT_TYPES[self.sort_combo.currentText()])
        self.worker.progress.connect(self.progress.setValue)
        self.worker.finished_ok.connect(self.on_crawled)
        self.worker.failed.connect(self.on_failed)
        self.worker.start()

    def on_failed(self, message):
        self.progress.setVisible(False)
        self.run_btn.setEnabled(True)
        self.statusBar().showMessage("수집 실패")
        QMessageBox.critical(self, "수집 실패", message)

    def on_crawled(self, df, total, name):
        self.progress.setVisible(False)
        self.run_btn.setEnabled(True)
        if df.empty:
            self.statusBar().showMessage("수집된 리뷰가 없습니다.")
            QMessageBox.information(self, "리뷰 없음", "이 상품에는 리뷰가 없습니다.")
            return
        self.raw, self.product_name = df, name
        self.reanalyze()
        msg = f"분석 완료: {name} — 전체 리뷰 {total:,}개 중 {len(df):,}개 수집 · 분석"
        if total < self.count_spin.value():
            msg += f"  (이 상품의 리뷰는 {total:,}개뿐이라 전부 가져왔습니다)"
        self.statusBar().showMessage(msg)

    def reanalyze(self):
        if self.raw is None:
            return
        self.result = analyze(self.raw, self.criterion_combo.currentText())
        self.show_result()
        self.update_buttons()

    def show_result(self):
        res, s, counts = self.result, self.result["summary"], self.result["counts"]

        def set_tile(key, text, color=None, sub=""):
            self.stat_values[key].setText(text)
            self.stat_values[key].setStyleSheet(f"color: {color};" if color else "")
            self.stat_subs[key].setText(sub)

        total = s["total"]
        sub = f"평균 {s['avg_len']:.0f}자"
        if s["star_only"]:
            sub += f" · 별점만 {s['star_only']}개"
        set_tile("total", f"{total:,}개", sub=sub)
        for key, name in (("pos", "긍정"), ("neg", "부정"), ("neu", "중립")):
            set_tile(key, f"{counts[name]:,}개", SENTIMENT_COLORS[name], f"{counts[name] / total:.1%}")
        share = s["pos_share"]
        set_tile("share", f"{share:.1f}%", COLORS["positive"] if share >= 50 else COLORS["negative"],
                 "긍정 / (긍정 + 부정)")
        set_tile("star", f"★ {s['avg_star']:.2f}", COLORS["accent"], "5점 만점")
        first, last = s["period"]
        set_tile("period", f"{(last - first).days + 1}일", sub=f"{first:%Y-%m-%d} ~ {last:%Y-%m-%d}")

        self.redraw_charts()

        cols = ["작성일", "작성자", "별점", "감성", "점수", "긍정 키워드", "부정 키워드", "리뷰"]
        fill_table(self.review_table, res["data"][cols], stretch_col="리뷰")
        fill_table(self.stats_table, res["by_sentiment"].rename_axis("감성").reset_index())
        cross = res["star_cross"].copy()
        cross.index = [f"{i}점" for i in cross.index]
        fill_table(self.cross_table, cross.rename_axis("별점 \\ 텍스트 감성").reset_index())
        daily = res["daily"].sort_index(ascending=False).reset_index()
        daily["날짜"] = daily["날짜"].astype(str)
        fill_table(self.daily_table, daily)

    def redraw_charts(self):
        if self.result is None:
            return
        draw_pie(self.pie_panel.figure, self.result, self.neutral_combo.currentIndex() == 0, self.product_name)
        self.pie_panel.canvas.draw_idle()
        draw_keywords(self.keyword_panel.figure, self.result)
        self.keyword_panel.canvas.draw_idle()
        draw_stars(self.star_panel.figure, self.result)
        self.star_panel.canvas.draw_idle()

    def update_buttons(self):
        has_result = self.result is not None
        self.save_xlsx_btn.setEnabled(has_result)
        self.save_img_btn.setEnabled(
            has_result and self.tabs.currentWidget() in (self.pie_panel, self.keyword_panel, self.star_panel))

    def save_image(self):
        panel = self.tabs.currentWidget()
        default = {self.pie_panel: "daiso_review_pie.png", self.keyword_panel: "daiso_review_keywords.png",
                   self.star_panel: "daiso_review_stars.png"}[panel]
        path, _ = QFileDialog.getSaveFileName(self, "그래프 저장", default, "PNG 이미지 (*.png)")
        if path:
            panel.figure.savefig(path, dpi=150, facecolor=COLORS["surface"])
            self.statusBar().showMessage(f"저장했습니다: {path}")

    def save_xlsx(self):
        path, _ = QFileDialog.getSaveFileName(self, "분석 결과 저장", "daiso_review_analysis.xlsx", "엑셀 파일 (*.xlsx)")
        if not path:
            return
        res = self.result
        data = res["data"].copy()
        for col in ("긍정 키워드", "부정 키워드"):
            data[col] = data[col].str.join(", ")
        try:
            with pd.ExcelWriter(path) as xw:
                data.to_excel(xw, sheet_name="리뷰", index=False)
                res["by_sentiment"].to_excel(xw, sheet_name="감성별통계")
                res["star_cross"].to_excel(xw, sheet_name="별점x텍스트감성")
                res["pos_keywords"].to_excel(xw, sheet_name="긍정키워드")
                res["neg_keywords"].to_excel(xw, sheet_name="부정키워드")
                res["daily"].to_excel(xw, sheet_name="날짜별")
        except PermissionError:
            QMessageBox.warning(self, "저장 실패", "파일이 다른 프로그램(엑셀 등)에서 열려 있는지 확인하세요.")
            return
        self.statusBar().showMessage(f"저장했습니다: {path}")


def resource_path(name):
    """PyInstaller 실행파일에서는 임시 압축해제 폴더(_MEIPASS), 평소에는 프로젝트 루트에서 찾는다."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, name)


def main():
    app = QApplication(sys.argv)
    app.setStyleSheet(STYLESHEET)
    app.setWindowIcon(QIcon(resource_path("app.ico")))
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
