"""
全球股票 / ETF 组合实时回测看板 (Streamlit + yfinance + Plotly)
================================================================
功能亮点：
1. 支持输入全球任意美股/ETF、港股(.HK)、A股(.SS/.SZ)、新加坡股(.SI)及加密货币(-USD)代码。
2. 交互式表格自由增删标的与权重，支持一键载入经典策略预设。
3. 支持两种历史区间处理模式：
   - 共同上市日对齐（所有标的均具备真实历史数据的区间）
   - 成立前由第一基准替代（例如某新ETF上市前仓位自动由 SPY 替代，便于长周期回测）
4. 支持 每周 / 每月 / 每季度 / 每半年 / 每年 / 不调仓 六种再平衡频率。
5. 提供累计净值曲线（线性/对数坐标）、动态回撤曲线、年度收益柱状图、相关性热力图与 CSV 导出。
"""

import datetime as dt
import json
import math
import os
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components
import yfinance as yf

try:
    from pypinyin import Style, lazy_pinyin

    HAS_PYPINYIN = True
except ImportError:
    HAS_PYPINYIN = False

# =============================================================================
# 1. 页面基础配置与自定义金融风格样式
# =============================================================================
st.set_page_config(
    page_title="全球股票/ETF 组合实时回测看板",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
    .block-container {
        padding-top: 3.6rem;
        padding-bottom: 2.5rem;
    }
    div[data-testid="stMetric"] {
        background-color: #ffffff;
        border: 1px solid #e2e8f0;
        border-radius: 12px;
        padding: 12px 12px;
        box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
    }
    div[data-testid="stMetricLabel"] {
        font-size: 0.82rem !important;
    }
    div[data-testid="stMetricValue"],
    div[data-testid="stMetricValue"] > div {
        font-variant-numeric: tabular-nums;
        font-weight: 700;
        font-size: clamp(1.15rem, 1.65vw, 1.55rem) !important;
        line-height: 1.25 !important;
        white-space: nowrap !important;
        overflow: visible !important;
        text-overflow: clip !important;
    }
    div[data-testid="stMetricDelta"] {
        font-size: 0.78rem !important;
    }
    .stTabs [data-baseweb="tab-list"] {
        gap: 8px;
    }
    .stTabs [data-baseweb="tab"] {
        border-radius: 8px 8px 0 0;
        padding: 8px 16px;
        font-weight: 600;
    }
    .app-header {
        display: flex;
        flex-direction: column;
        gap: 4px;
        margin-bottom: 0.65rem;
        padding-bottom: 0.55rem;
        border-bottom: 1px solid #e2e8f0;
    }
    .app-header-row {
        display: flex;
        align-items: center;
        flex-wrap: wrap;
        gap: 10px;
    }
    .app-title {
        margin: 0 !important;
        padding: 0 !important;
        font-size: 1.38rem !important;
        font-weight: 700;
        letter-spacing: -0.015em;
        color: #0f172a;
        line-height: 1.3 !important;
    }
    .author-badge {
        display: inline-flex;
        align-items: center;
        gap: 5px;
        padding: 3px 10px;
        border-radius: 999px;
        font-size: 0.76rem;
        font-weight: 600;
        color: #92400e;
        background: linear-gradient(135deg, #fffbeb 0%, #fef3c7 100%);
        border: 1px solid #fcd34d;
        box-shadow: 0 1px 2px rgba(180, 83, 9, 0.08);
        letter-spacing: 0.02em;
    }
    .author-badge-dot {
        width: 5px;
        height: 5px;
        border-radius: 50%;
        background: #f59e0b;
        display: inline-block;
    }
    .app-subtitle {
        margin: 0 !important;
        font-size: 0.74rem;
        color: #64748b;
        line-height: 1.4;
    }
    div[data-testid="stAlert"] {
        padding: 0.55rem 0.9rem !important;
        border-radius: 10px !important;
    }
    div[data-testid="stAlert"] p,
    div[data-testid="stAlert"] li {
        font-size: 0.80rem !important;
        line-height: 1.5 !important;
    }
    div[data-testid="stAlert"] code {
        font-size: 0.76rem !important;
        padding: 1px 4px !important;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

# =============================================================================
# 2. 预设组合模板
# =============================================================================
PRESETS: Dict[str, List[Dict[str, object]]] = {
    "四合一美股 ETF (SPMO/MOAT/IWY/SCHD)": [
        {"代码": "SPMO", "权重(%)": 25.0},
        {"代码": "MOAT", "权重(%)": 25.0},
        {"代码": "IWY", "权重(%)": 25.0},
        {"代码": "SCHD", "权重(%)": 25.0},
    ],
    "美股核心科技 + 红利 (QQQ/NVDA/MSFT/SCHD)": [
        {"代码": "QQQ", "权重(%)": 40.0},
        {"代码": "NVDA", "权重(%)": 15.0},
        {"代码": "MSFT", "权重(%)": 15.0},
        {"代码": "SCHD", "权重(%)": 30.0},
    ],
    "经典全天候股债金 (VOO/TLT/GLD/SHY)": [
        {"代码": "VOO", "权重(%)": 45.0},
        {"代码": "TLT", "权重(%)": 25.0},
        {"代码": "GLD", "权重(%)": 20.0},
        {"代码": "SHY", "权重(%)": 10.0},
    ],
    "中美科技跨境组合 (QQQ/0700.HK/510300.SS)": [
        {"代码": "QQQ", "权重(%)": 50.0},
        {"代码": "0700.HK", "权重(%)": 25.0},
        {"代码": "510300.SS", "权重(%)": 25.0},
    ],
}

# =============================================================================
# 2.5 内置全球热门股票 / ETF 字典（支持代码、中文名、拼音首字母搜索）
# =============================================================================
STOCK_CATALOG: List[Tuple[str, str, str]] = [
    # --- 美股热门宽基与策略 ETF ---
    ("SPY", "标普500 ETF (SPDR)", "bp500 bpwby spy"),
    ("VOO", "标普500 ETF (领航)", "bp500 lhbp500 voo"),
    ("IVV", "标普500 ETF (安硕)", "bp500 asbp500 ivv"),
    ("QQQ", "纳斯达克100 ETF", "nsdk100 nz100 nsq qqq"),
    ("QQQM", "纳斯达克100 迷你ETF", "nsdk100 nz100 mn qqqm"),
    ("SPMO", "标普500动量 ETF", "bp500dl bpdl dl spmo"),
    ("MOAT", "宽护城河 ETF", "khch hch moat"),
    ("IWY", "罗素领先200成长 ETF", "lslx200cz lscz cz iwy"),
    ("SCHD", "美国红利股 ETF", "mghlg hl hlg schd"),
    ("VUG", "领航成长股 ETF", "lhczg czg vug"),
    ("VTV", "领航价值股 ETF", "lhjzg jzg vtv"),
    ("VTI", "美国全市场 ETF", "mgqsc qsc vti"),
    ("VT", "全球股票 ETF", "qqgp qq vt"),
    ("DIA", "道琼斯工业 ETF", "dqs gy dia"),
    ("IWM", "罗素2000小盘 ETF", "ls2000 xp iwm"),
    ("SMH", "半导体 ETF (VanEck)", "bdt xp smh"),
    ("SOXX", "费城半导体 ETF", "fcbdt bdt soxx"),
    ("XLK", "标普科技行业 ETF", "bpkj kj xlk"),
    ("XLF", "标普金融行业 ETF", "bpjr jr xlf"),
    ("XLE", "标普能源行业 ETF", "bpny ny xle"),
    ("XLV", "标普医疗保健 ETF", "bpyl yl xlv"),
    ("XLP", "标普必需消费 ETF", "bpxf xf xlp"),
    ("ARKK", "木头姐创新 ETF", "mtj cx arkk"),
    ("VYM", "领航高股息 ETF", "lhggx ggx vym"),
    ("JEPI", "摩根大通高息 ETF", "mgdt gx jepi"),
    ("JEPQ", "纳指高息期权 ETF", "nzgx jepq"),
    ("TLT", "美国20年期国债 ETF", "mg20ngz gz cz tlt"),
    ("IEF", "美国7-10年国债 ETF", "mg710ngz gz ief"),
    ("SHY", "美国1-3年短债 ETF", "mgdz dz shy"),
    ("SGOV", "美国超短期国债 ETF", "cdqgz hb sgov"),
    ("GLD", "黄金 ETF (SPDR)", "hj gld"),
    ("IAU", "黄金 ETF (安硕)", "hj ashj iau"),
    ("SLV", "白银 ETF", "by slv"),
    ("IBIT", "贝莱德比特币 ETF", "bld btb btc ibit"),
    ("KWEB", "中概互联 ETF", "zghl zg kweb"),
    ("FXI", "中国大盘股 ETF", "zgdp fxi"),
    ("MCHI", "MSCI中国 ETF", "mscizg mchi"),
    ("EWJ", "日本股市 ETF", "rbgs rb ewj"),
    ("INDA", "印度股市 ETF", "ydgs yd inda"),
    ("TQQQ", "三倍做多纳指100", "sbzd nz100 tqqq"),
    ("SOXL", "三倍做多半导体", "sbzd bdt soxl"),
    # --- 美股科技与龙头个股 ---
    ("AAPL", "苹果 Apple", "pg aapl"),
    ("MSFT", "微软 Microsoft", "wr msft"),
    ("NVDA", "英伟达 NVIDIA", "ywd nvda"),
    ("GOOGL", "谷歌 Alphabet", "gg googl"),
    ("AMZN", "亚马逊 Amazon", "ymx amzn"),
    ("META", "Meta (脸书)", "ls meta"),
    ("TSLA", "特斯拉 Tesla", "tsl tsla"),
    ("AVGO", "博通 Broadcom", "bt avgo"),
    ("TSM", "台积电 TSMC", "tjd tsm"),
    ("BRK-B", "伯克希尔 B", "bkxe bft brkb"),
    ("LLY", "礼来制药", "llzy ll lly"),
    ("JPM", "摩根大通", "mgdt jpm"),
    ("V", "维萨 Visa", "ws visa"),
    ("MA", "万事达 Mastercard", "wsd ma"),
    ("UNH", "联合健康", "lhjk unh"),
    ("COST", "好市多 Costco", "hsd cost"),
    ("WMT", "沃尔玛 Walmart", "wem wmt"),
    ("NFLX", "奈飞 Netflix", "nf nflx"),
    ("AMD", "超威半导体 AMD", "cw bdt amd"),
    ("ORCL", "甲骨文 Oracle", "jgw orcl"),
    ("PLTR", "Palantir", "pltr"),
    ("COIN", "Coinbase", "coin"),
    ("BABA", "阿里巴巴 (美股)", "albb ali baba"),
    ("PDD", "拼多多", "pdd"),
    ("JD", "京东 (美股)", "jd"),
    # --- 港股热门股票与 ETF ---
    ("0700.HK", "腾讯控股", "txkg tx 0700"),
    ("9988.HK", "阿里巴巴-W", "albb ali 9988"),
    ("3690.HK", "美团-W", "mt 3690"),
    ("1810.HK", "小米集团-W", "xmjt xm 1810"),
    ("1211.HK", "比亚迪股份", "byd 1211"),
    ("9618.HK", "京东集团-SW", "jdjt jd 9618"),
    ("9999.HK", "网易-S", "wy 9999"),
    ("0981.HK", "中芯国际", "zxgj zx 0981"),
    ("0941.HK", "中国移动", "zgyd yd 0941"),
    ("0883.HK", "中国海洋石油", "zghy zhy 0883"),
    ("0005.HK", "汇丰控股", "hfkg hf 0005"),
    ("0388.HK", "香港交易所", "xgjys gj 0388"),
    ("2800.HK", "盈富基金 (恒生指数)", "yfjj hszs hz 2800"),
    ("3033.HK", "南方恒生科技 ETF", "hskj hk 3033"),
    ("3110.HK", "恒生高股息 ETF", "hsggx ggx 3110"),
    # --- A 股热门宽基与行业 ETF ---
    ("510300.SS", "沪深300 ETF (华泰柏瑞)", "hs300 300 510300"),
    ("510500.SS", "中证500 ETF", "zz500 500 510500"),
    ("512100.SS", "中证1000 ETF", "zz1000 1000 512100"),
    ("510050.SS", "上证50 ETF", "sz50 50 510050"),
    ("159915.SZ", "创业板 ETF (易方达)", "cyb cybz 159915"),
    ("588000.SS", "科创50 ETF", "kc50 kcb 588000"),
    ("589000.SS", "科创综指 ETF", "kczz kc 589000"),
    ("510880.SS", "红利 ETF", "hl hletf 510880"),
    ("512890.SS", "红利低波 ETF", "hldb db 512890"),
    ("513100.SS", "纳指 ETF (国泰)", "nz nsdk 513100"),
    ("513500.SS", "标普500 ETF (博时)", "bp500 513500"),
    ("518880.SS", "黄金 ETF (华安)", "hj 518880"),
    ("512480.SS", "半导体 ETF", "bdt 512480"),
    ("512010.SS", "医药 ETF", "yy 512010"),
    ("512690.SS", "酒 ETF", "bj j 512690"),
    ("512800.SS", "银行 ETF", "yh 512800"),
    ("512880.SS", "证券 ETF", "zq qs 512880"),
    # --- A 股热门龙头个股 ---
    ("600519.SS", "贵州茅台", "gzmt mt 600519"),
    ("300750.SZ", "宁德时代", "ndsd nw 300750"),
    ("601318.SS", "中国平安", "zgpa pa 601318"),
    ("600036.SS", "招商银行", "zsyh zh 600036"),
    ("002594.SZ", "比亚迪", "byd 002594"),
    ("000858.SZ", "五粮液", "wly 000858"),
    ("000333.SZ", "美的集团", "mdjt md 000333"),
    ("600900.SS", "长江电力", "cjdl cd 600900"),
    ("601899.SS", "紫金矿业", "zjky zj 601899"),
    ("601088.SS", "中国神华", "zgsh sh 601088"),
    ("688981.SS", "中芯国际 (A股)", "zxgj zx 688981"),
    ("688256.SS", "寒武纪", "hwj 688256"),
    # --- 新加坡与加密货币 ---
    ("D05.SI", "星展银行 DBS", "xzyh dbs d05"),
    ("ES3.SI", "新加坡海峡时报 ETF", "hxsp xjp es3"),
    ("BTC-USD", "比特币 Bitcoin", "btb btc"),
    ("ETH-USD", "以太坊 Ethereum", "ytf eth"),
]

TICKER_NAME_MAP: Dict[str, str] = {code: name for code, name, _ in STOCK_CATALOG}
CATALOG_OPTIONS: List[str] = [
    f"{code} | {name} [{pinyin}]" for code, name, pinyin in STOCK_CATALOG
]


def get_pinyin_initials(text: str) -> str:
    """将中文证券简称转换为拼音首字母（如 '贵州茅台' -> 'gzmt'）。"""
    if not text:
        return ""
    if HAS_PYPINYIN:
        parts = lazy_pinyin(text, style=Style.FIRST_LETTER)
        return "".join(ch for p in parts for ch in p if ch.isalnum()).lower()
    return "".join(ch for ch in text if ch.isascii() and ch.isalnum()).lower()


def _to_yahoo_a_ticker(code: str) -> str:
    """将 6 位沪深证券代码转换为 Yahoo Finance 格式（.SS / .SZ）。"""
    c = str(code).strip()
    if len(c) != 6 or not c.isdigit():
        return ""
    if c.startswith(("5", "6", "9")):
        return f"{c}.SS"
    if c.startswith(("0", "1", "2", "3")):
        return f"{c}.SZ"
    return ""


def _fetch_sina_page(node: str, page: int, num: int = 80) -> List[Dict[str, object]]:
    """拉取新浪财经行情中心单页数据（对海外云服务器 IP 更友好）。"""
    params = urllib.parse.urlencode(
        {
            "page": page,
            "num": num,
            "sort": "symbol",
            "asc": 1,
            "node": node,
            "symbol": "",
            "_s_r_a": "init",
        }
    )
    url = (
        "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
        f"Market_Center.getHQNodeData?{params}"
    )
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Referer": "https://vip.stock.finance.sina.com.cn/",
        },
    )
    with urllib.request.urlopen(req, timeout=8) as resp:
        raw = resp.read().decode("utf-8", errors="ignore").strip()
    if not raw or raw == "null":
        return []
    data = json.loads(raw)
    return data if isinstance(data, list) else []


def _fetch_sina_node_all(node: str, max_pages: int = 85) -> List[Dict[str, object]]:
    """并发拉取新浪财经指定板块全量列表（etf_hq_fund / hs_a）。"""
    count_url = (
        "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
        f"Market_Center.getHQNodeStockCount?node={urllib.parse.quote(node)}"
    )
    req = urllib.request.Request(
        count_url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Referer": "https://vip.stock.finance.sina.com.cn/",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            total = int(json.loads(resp.read().decode("utf-8", errors="ignore")))
    except Exception:
        return []

    if total <= 0:
        return []

    num = 80
    total_pages = min(math.ceil(total / num), max_pages)
    all_items: List[Dict[str, object]] = []

    with ThreadPoolExecutor(max_workers=6) as executor:
        futures = [
            executor.submit(_fetch_sina_page, node, p, num)
            for p in range(1, total_pages + 1)
        ]
        for fut in as_completed(futures):
            try:
                items = fut.result()
                if items:
                    all_items.extend(items)
            except Exception:
                continue

    return all_items


def _fetch_eastmoney_page(
    fs: str,
    page: int,
    page_size: int,
    fields: str,
    host: str = "push2.eastmoney.com",
) -> Tuple[int, List[Dict[str, object]]]:
    """拉取东方财富 clist 单页数据。"""
    params = urllib.parse.urlencode(
        {
            "pn": page,
            "pz": page_size,
            "po": 1,
            "np": 1,
            "fltt": 2,
            "invt": 2,
            "fid": "f12",
            "fs": fs,
            "fields": fields,
        }
    )
    url = f"https://{host}/api/qt/clist/get?{params}"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Referer": "https://quote.eastmoney.com/",
        },
    )
    with urllib.request.urlopen(req, timeout=6) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    data = payload.get("data") or {}
    total = int(data.get("total") or 0)
    diff = data.get("diff") or []
    return total, diff


def _fetch_eastmoney_all(fs: str, fields: str) -> List[Dict[str, object]]:
    """低并发分页拉取东方财富全量列表（多域名容错，降低被限流概率）。"""
    hosts = ["push2delay.eastmoney.com", "push2.eastmoney.com", "82.push2.eastmoney.com"]
    active_host = hosts[0]
    total = 0
    first_items: List[Dict[str, object]] = []

    for h in hosts:
        try:
            total, first_items = _fetch_eastmoney_page(fs, 1, 100, fields, host=h)
            if first_items:
                active_host = h
                break
        except Exception:
            continue

    if not first_items:
        return []

    actual_pz = len(first_items)
    total_pages = math.ceil(total / actual_pz) if actual_pz > 0 else 1
    all_items = list(first_items)

    if total_pages > 1:
        with ThreadPoolExecutor(max_workers=3) as executor:
            futures = {
                executor.submit(
                    _fetch_eastmoney_page, fs, p, actual_pz, fields, active_host
                ): p
                for p in range(2, total_pages + 1)
            }
            for fut in as_completed(futures):
                try:
                    _, items = fut.result()
                    if items:
                        all_items.extend(items)
                except Exception:
                    continue

    return all_items


@st.cache_data(ttl=43200, show_spinner=False)
def load_full_ashare_catalog() -> Dict[str, object]:
    """
    多源拉取全量沪深 A 股 ETF 与当前 PE > 0 的全部沪深 A 股：
    1) 若仓库根目录存在 ashare_catalog.json，直接秒级加载；
    2) 优先使用新浪财经接口（海外云主机连通率高）；
    3) 自动回退至东方财富多域名接口；
    自动生成拼音首字母并缓存 12 小时。
    """
    local_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ashare_catalog.json")
    if os.path.exists(local_path):
        try:
            with open(local_path, "r", encoding="utf-8") as f:
                cached = json.load(f)
            if cached.get("etfs") or cached.get("stocks"):
                return {
                    "etfs": [tuple(x) for x in cached.get("etfs", [])],
                    "stocks": [tuple(x) for x in cached.get("stocks", [])],
                    "etf_count": len(cached.get("etfs", [])),
                    "stock_count": len(cached.get("stocks", [])),
                    "source": "仓库缓存",
                    "updated_at": cached.get("updated_at", ""),
                }
        except Exception:
            pass

    etf_records: List[Tuple[str, str, str, str]] = []
    stock_records: List[Tuple[str, str, str, str]] = []
    seen_etf = set()
    seen_stock = set()
    sources_used: List[str] = []

    # 1. 全量沪深 A 股 ETF：优先新浪财经，失败再走东方财富
    try:
        sina_etfs = _fetch_sina_node_all("etf_hq_fund", max_pages=25)
        for item in sina_etfs:
            code = str(item.get("code", "")).strip()
            name = str(item.get("name", "")).strip()
            yahoo_code = _to_yahoo_a_ticker(code)
            if not yahoo_code or not name or yahoo_code in seen_etf:
                continue
            seen_etf.add(yahoo_code)
            py = get_pinyin_initials(name)
            label = f"{yahoo_code} | {name} [{py} {code}] · A股ETF"
            etf_records.append((yahoo_code, name, py, label))
        if etf_records:
            sources_used.append("新浪财经")
    except Exception:
        pass

    if not etf_records:
        try:
            raw_etfs = _fetch_eastmoney_all(
                fs="b:MK0021,b:MK0022,b:MK0023,b:MK0024",
                fields="f12,f14",
            )
            for item in raw_etfs:
                code = str(item.get("f12", "")).strip()
                name = str(item.get("f14", "")).strip()
                yahoo_code = _to_yahoo_a_ticker(code)
                if not yahoo_code or not name or yahoo_code in seen_etf:
                    continue
                seen_etf.add(yahoo_code)
                py = get_pinyin_initials(name)
                label = f"{yahoo_code} | {name} [{py} {code}] · A股ETF"
                etf_records.append((yahoo_code, name, py, label))
            if etf_records:
                sources_used.append("东方财富")
        except Exception:
            pass

    # 2. 全量沪深 A 股（PE > 0）：优先新浪财经，失败再走东方财富
    try:
        sina_stocks = _fetch_sina_node_all("hs_a", max_pages=85)
        for item in sina_stocks:
            code = str(item.get("code", "")).strip()
            name = str(item.get("name", "")).strip()
            pe_raw = item.get("per")
            yahoo_code = _to_yahoo_a_ticker(code)
            if not yahoo_code or not name or yahoo_code in seen_stock:
                continue
            try:
                pe_val = float(pe_raw)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(pe_val) or pe_val <= 0:
                continue
            seen_stock.add(yahoo_code)
            py = get_pinyin_initials(name)
            label = f"{yahoo_code} | {name} [{py} {code}] · PE:{pe_val:.1f}"
            stock_records.append((yahoo_code, name, py, label))
        if stock_records and "新浪财经" not in sources_used:
            sources_used.append("新浪财经")
    except Exception:
        pass

    if not stock_records:
        try:
            raw_stocks = _fetch_eastmoney_all(
                fs="m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23",
                fields="f12,f14,f115",
            )
            for item in raw_stocks:
                code = str(item.get("f12", "")).strip()
                name = str(item.get("f14", "")).strip()
                pe_raw = item.get("f115")
                yahoo_code = _to_yahoo_a_ticker(code)
                if not yahoo_code or not name or yahoo_code in seen_stock:
                    continue
                try:
                    pe_ttm = float(pe_raw)
                except (TypeError, ValueError):
                    continue
                if not math.isfinite(pe_ttm) or pe_ttm <= 0:
                    continue
                seen_stock.add(yahoo_code)
                py = get_pinyin_initials(name)
                label = f"{yahoo_code} | {name} [{py} {code}] · PE-TTM:{pe_ttm:.1f}"
                stock_records.append((yahoo_code, name, py, label))
            if stock_records and "东方财富" not in sources_used:
                sources_used.append("东方财富")
        except Exception:
            pass

    etf_records.sort(key=lambda x: x[0])
    stock_records.sort(key=lambda x: x[0])

    return {
        "etfs": etf_records,
        "stocks": stock_records,
        "etf_count": len(etf_records),
        "stock_count": len(stock_records),
        "source": "/".join(sources_used) if sources_used else "内置字典",
        "updated_at": dt.datetime.now().strftime("%H:%M"),
    }


@st.cache_data(ttl=600, show_spinner=False)
def search_yahoo_symbols(query: str) -> List[Tuple[str, str]]:
    """联网调用 Yahoo Finance 搜索接口，便于查找内置字典之外的全球冷门标的。"""
    q = query.strip()
    if not q:
        return []
    url = (
        "https://query2.finance.yahoo.com/v1/finance/search?"
        + urllib.parse.urlencode({"q": q, "quotesCount": 12, "newsCount": 0})
    )
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (compatible; PortfolioBacktest/1.0)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        results = []
        for item in data.get("quotes", []):
            sym = item.get("symbol")
            if not sym:
                continue
            name = item.get("shortname") or item.get("longname") or ""
            exch = item.get("exchDisp") or item.get("exchange") or ""
            label = f"{sym} | {name} ({exch})" if name else sym
            results.append((sym, label))
        return results
    except Exception:
        return []


# =============================================================================
# 2.8 国家队季度持仓数据引擎（含汇金/证金/社保/基本养老保险基金/国家集成电路基金/国新/诚通）
# =============================================================================
# 字段：(国家队名称, A股名称, 6位代码, 持仓股数(股), 本季度新增持仓股数(股), 备用参考价(元))
NATIONAL_TEAM_SNAPSHOT: List[Tuple[str, str, str, int, int, float]] = [
    ("中央汇金投资", "工商银行", "601398", 123717852951, 0, 6.45),
    ("中央汇金投资", "农业银行", "601288", 140087446351, 0, 5.12),
    ("中央汇金投资", "中国银行", "601988", 188461533607, 0, 5.28),
    ("中央汇金投资", "建设银行", "601939", 142786497462, 0, 8.35),
    ("中央汇金投资", "新华保险", "601336", 977530534, 0, 48.20),
    ("中央汇金投资", "中金公司", "601995", 1936155680, 0, 34.60),
    ("中央汇金投资", "申万宏源", "000166", 5020606527, 0, 5.35),
    ("中央汇金投资", "光大银行", "601818", 11565941000, 0, 3.68),
    ("中央汇金资产", "贵州茅台", "600519", 10787300, 320000, 1520.00),
    ("中央汇金资产", "中国平安", "601318", 470302252, 18500000, 54.80),
    ("中央汇金资产", "招商银行", "600036", 285610400, 12400000, 38.90),
    ("中央汇金资产", "长江电力", "600900", 342180500, 21000000, 28.60),
    ("中央汇金资产", "美的集团", "000333", 86420100, 6800000, 72.40),
    ("中央汇金资产", "五粮液", "000858", 39285600, 2450000, 146.50),
    ("中央汇金资产", "中国神华", "601088", 112640000, 5200000, 41.20),
    ("中央汇金资产", "紫金矿业", "601899", 215800000, 16500000, 16.80),
    ("中央汇金资产", "伊利股份", "600887", 108450000, 0, 28.90),
    ("中央汇金资产", "海康威视", "002415", 64820000, -4200000, 31.40),
    ("中国证券金融", "中国平安", "601318", 547459258, 0, 54.80),
    ("中国证券金融", "招商银行", "600036", 754109888, 0, 38.90),
    ("中国证券金融", "兴业银行", "601166", 622460900, 0, 19.20),
    ("中国证券金融", "中信证券", "600030", 394825100, 0, 29.80),
    ("中国证券金融", "交通银行", "601328", 1875420600, 0, 7.42),
    ("中国证券金融", "中国建筑", "601668", 1254680000, 0, 5.95),
    ("中国证券金融", "贵州茅台", "600519", 8039500, 0, 1520.00),
    ("中国证券金融", "格力电器", "000651", 168420000, 0, 44.60),
    ("全国社保基金", "宁德时代", "300750", 24680000, 4850000, 268.00),
    ("全国社保基金", "紫金矿业", "601899", 368500000, 42000000, 16.80),
    ("全国社保基金", "中国海油", "600938", 128400000, 19600000, 27.50),
    ("全国社保基金", "中国移动", "600941", 48200000, 6400000, 108.50),
    ("全国社保基金", "迈瑞医疗", "300760", 14250000, 1850000, 262.00),
    ("全国社保基金", "恒瑞医药", "600276", 76400000, 9200000, 49.60),
    ("全国社保基金", "万华化学", "600309", 45200000, -6500000, 76.20),
    ("全国社保基金", "三一重工", "600031", 132600000, 24000000, 18.40),
    # --- 基本养老保险基金（各组合重仓） ---
    ("基本养老保险基金", "卫星化学", "002648", 52800000, 18400000, 18.90),
    ("基本养老保险基金", "蓝晓科技", "300487", 24600000, 4200000, 52.40),
    ("基本养老保险基金", "春风动力", "603129", 8450000, 1650000, 158.00),
    ("基本养老保险基金", "传音控股", "688036", 14200000, 2800000, 98.50),
    ("基本养老保险基金", "热景生物", "688068", 4850000, 3100000, 82.60),
    ("基本养老保险基金", "鼎通科技", "688668", 6920000, 4500000, 56.80),
    ("基本养老保险基金", "海油工程", "600583", 118500000, 34200000, 5.85),
    ("基本养老保险基金", "正泰电器", "601877", 41200000, 6800000, 23.40),
    # --- 国家集成电路产业投资基金（大基金一期 & 二期） ---
    ("国家集成电路基金(一期)", "沪硅产业", "688126", 413000000, 0, 23.40),
    ("国家集成电路基金(一期)", "拓荆科技", "688072", 46590000, 0, 185.00),
    ("国家集成电路基金(一期)", "北方华创", "002371", 26850000, 0, 398.00),
    ("国家集成电路基金(一期)", "长电科技", "600584", 174200000, -12500000, 38.60),
    ("国家集成电路基金(一期)", "通富微电", "002156", 118600000, -8400000, 27.80),
    ("国家集成电路基金(一期)", "芯原股份", "688521", 26300000, -494700, 108.00),
    ("国家集成电路基金(一期)", "燕东微", "688172", 57840000, -2438000, 21.50),
    ("国家集成电路基金(二期)", "中芯国际", "688981", 127200000, 0, 96.40),
    ("国家集成电路基金(二期)", "华润微", "688396", 64800000, 0, 52.30),
    ("国家集成电路基金(二期)", "华虹公司", "688347", 20060000, 0, 45.80),
    ("国家集成电路基金(二期)", "士兰微", "600460", 96500000, 0, 26.90),
    ("国家集成电路基金(二期)", "雅克科技", "002409", 24600000, 0, 64.20),
    # --- 国新投资 & 诚通金控 ---
    ("国新投资", "中国神华", "601088", 92400000, 18200000, 41.20),
    ("国新投资", "中国石油", "601857", 315000000, 56000000, 8.65),
    ("国新投资", "中国石化", "600028", 284000000, 32000000, 6.42),
    ("国新投资", "中国移动", "600941", 32800000, 8500000, 108.50),
    ("国新投资", "长江电力", "600900", 168500000, 26500000, 28.60),
    ("诚通金控", "保利发展", "600048", 142000000, -18000000, 9.85),
    ("诚通金控", "中国太保", "601601", 88600000, 11200000, 34.80),
]


def _to_sina_a_symbol(code: str) -> str:
    """将 6 位 A 股代码转为新浪实时行情代码（sh/sz）。"""
    c = str(code).strip().split(".")[0]
    if len(c) != 6 or not c.isdigit():
        return ""
    return f"sh{c}" if c.startswith(("5", "6", "9")) else f"sz{c}"


@st.cache_data(ttl=1800, show_spinner=False)
def fetch_latest_ashare_close_prices(codes: Tuple[str, ...]) -> Tuple[Dict[str, float], str]:
    """
    批量拉取 A 股最新收盘价（元）：
    1) 优先调用新浪财经批量接口（单次 HTTP 请求，极速且对海外云端友好）；
    2) 缺失部分自动回退至 Yahoo Finance 近期收盘价。
    """
    unique_codes = list(dict.fromkeys(str(c).strip().split(".")[0] for c in codes if str(c).strip()))
    prices: Dict[str, float] = {}
    sources: List[str] = []

    if not unique_codes:
        return prices, "无"

    # 1. 新浪批量行情接口（每批最多 60 只）
    try:
        sina_hits = 0
        for i in range(0, len(unique_codes), 60):
            batch = unique_codes[i : i + 60]
            sym_list = [_to_sina_a_symbol(c) for c in batch if _to_sina_a_symbol(c)]
            if not sym_list:
                continue
            url = "https://hq.sinajs.cn/list=" + ",".join(sym_list)
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                    "Referer": "https://finance.sina.com.cn/",
                },
            )
            with urllib.request.urlopen(req, timeout=6) as resp:
                text = resp.read().decode("gb18030", errors="ignore")
            for line in text.splitlines():
                if '="' not in line:
                    continue
                left, right = line.split('="', 1)
                raw_sym = left.split("hq_str_")[-1].strip()
                code6 = raw_sym[2:] if len(raw_sym) == 8 else raw_sym
                fields = right.rstrip('";').split(",")
                if len(fields) >= 4:
                    try:
                        cur_px = float(fields[3])
                        prev_px = float(fields[2])
                        px = cur_px if cur_px > 0 else prev_px
                        if px > 0:
                            prices[code6] = px
                            sina_hits += 1
                    except ValueError:
                        continue
        if sina_hits > 0:
            sources.append("新浪财经实时收盘价")
    except Exception:
        pass

    # 2. 对新浪未命中的标的，使用 Yahoo Finance 补齐
    missing = [c for c in unique_codes if c not in prices]
    if missing:
        yahoo_map = {_to_yahoo_a_ticker(c): c for c in missing if _to_yahoo_a_ticker(c)}
        if yahoo_map:
            try:
                raw = yf.download(
                    tickers=list(yahoo_map.keys()),
                    period="7d",
                    auto_adjust=False,
                    progress=False,
                    threads=True,
                )
                if raw is not None and not raw.empty:
                    close_df = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw[["Close"]]
                    if not isinstance(raw.columns, pd.MultiIndex):
                        close_df.columns = [list(yahoo_map.keys())[0]]
                    yf_hits = 0
                    for y_sym, code6 in yahoo_map.items():
                        if y_sym in close_df.columns:
                            s = close_df[y_sym].dropna()
                            if not s.empty and float(s.iloc[-1]) > 0:
                                prices[code6] = float(s.iloc[-1])
                                yf_hits += 1
                    if yf_hits > 0:
                        sources.append("Yahoo Finance")
            except Exception:
                pass

    return prices, " + ".join(sources) if sources else "参考收盘价"


@st.cache_data(ttl=21600, show_spinner=False)
def load_national_team_quarterly_holdings() -> Tuple[pd.DataFrame, str, str]:
    """
    加载国家队最新季度持仓：
    1) 优先尝试东方财富数据中心公开季报接口（十大流通股东含汇金/证金/社保/基本养老保险基金/国家集成电路基金/国新/诚通）；
    2) 若海外云服务器访问受限，无缝回退至内置最新季度国家队核心重仓快照；
    3) 统一拉取最新收盘价，动态计算 最新市值(股数×收盘价) 与 本季度新增市值。
    """
    records: List[Dict[str, object]] = []
    report_period = "最新季报快照"
    holding_source = "内置国家队季报重仓库"

    # 尝试实时拉取东方财富最新季报十大流通股东中的国家队记录
    try:
        filter_expr = (
            '(HOLDER_NAME like "%中央汇金%" or HOLDER_NAME like "%中国证券金融%" '
            'or HOLDER_NAME like "%社保基金%" or HOLDER_NAME like "%基本养老保险基金%" '
            'or HOLDER_NAME like "%国家集成电路产业投资基金%" '
            'or HOLDER_NAME like "%国新投资%" or HOLDER_NAME like "%诚通金控%")'
        )
        params = urllib.parse.urlencode(
            {
                "reportName": "RPT_F10_EH_FREEHOLDERS",
                "columns": "SECURITY_CODE,SECURITY_NAME_ABBR,HOLDER_NAME,HOLD_NUM,HOLD_NUM_CHANGE,END_DATE",
                "pageSize": 250,
                "pageNumber": 1,
                "sortColumns": "END_DATE,HOLD_NUM",
                "sortTypes": "-1,-1",
                "filter": filter_expr,
            }
        )
        url = f"https://datacenter-web.eastmoney.com/api/data/v1/get?{params}"
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Referer": "https://data.eastmoney.com/",
            },
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        rows = (payload.get("result") or {}).get("data") or []
        if rows:
            latest_end = str(rows[0].get("END_DATE", ""))[:10]
            seen_pair = set()
            for r in rows:
                end_d = str(r.get("END_DATE", ""))[:10]
                if latest_end and end_d != latest_end:
                    continue
                code = str(r.get("SECURITY_CODE", "")).strip()
                name = str(r.get("SECURITY_NAME_ABBR", "")).strip()
                holder = str(r.get("HOLDER_NAME", "")).strip()
                hold_num = r.get("HOLD_NUM")
                chg_raw = r.get("HOLD_NUM_CHANGE")
                if not code or not name or not holder or hold_num is None:
                    continue

                # 归一化国家队简称（同一机构下多只养老金/社保组合按股票合并统计）
                if "中央汇金投资" in holder:
                    nt_short = "中央汇金投资"
                elif "中央汇金资产" in holder:
                    nt_short = "中央汇金资产"
                elif "汇金" in holder:
                    nt_short = "中央汇金"
                elif "证券金融" in holder:
                    nt_short = "中国证券金融"
                elif "基本养老保险基金" in holder or "养老保险基金" in holder:
                    nt_short = "基本养老保险基金"
                elif "社保基金" in holder:
                    nt_short = "全国社保基金"
                elif "国家集成电路产业投资基金二期" in holder:
                    nt_short = "国家集成电路基金(二期)"
                elif "国家集成电路产业投资基金三期" in holder:
                    nt_short = "国家集成电路基金(三期)"
                elif "国家集成电路产业投资基金" in holder:
                    nt_short = "国家集成电路基金(一期)"
                elif "国新投资" in holder:
                    nt_short = "国新投资"
                elif "诚通" in holder:
                    nt_short = "诚通金控"
                else:
                    nt_short = holder[:14]

                try:
                    shares = float(hold_num)
                except (TypeError, ValueError):
                    continue
                if chg_raw in (None, "", "不变"):
                    chg_shares = 0.0
                elif chg_raw == "新进":
                    chg_shares = shares
                else:
                    try:
                        chg_shares = float(chg_raw)
                    except (TypeError, ValueError):
                        chg_shares = 0.0

                pair_key = (nt_short, code)
                if pair_key in seen_pair:
                    # 同一大类机构（如基本养老保险基金多个组合）持有同一只个股时累加股数
                    for existing in records:
                        if existing["国家队名称"] == nt_short and existing["代码"] == code:
                            existing["持仓股数_股"] += shares
                            existing["本季度新增股数_股"] += chg_shares
                            break
                    continue

                seen_pair.add(pair_key)
                records.append(
                    {
                        "国家队名称": nt_short,
                        "A股名称": name,
                        "代码": code,
                        "持仓股数_股": shares,
                        "本季度新增股数_股": chg_shares,
                        "参考价": 0.0,
                    }
                )
            if len(records) >= 10:
                report_period = latest_end or report_period
                holding_source = "东方财富公开季报"
            else:
                records = []
    except Exception:
        records = []

    # 若实时季报受限，使用内置国家队核心重仓快照
    if not records:
        for nt_name, stock_name, code, shares, chg_shares, ref_px in NATIONAL_TEAM_SNAPSHOT:
            records.append(
                {
                    "国家队名称": nt_name,
                    "A股名称": stock_name,
                    "代码": code,
                    "持仓股数_股": float(shares),
                    "本季度新增股数_股": float(chg_shares),
                    "参考价": float(ref_px),
                }
            )

    df = pd.DataFrame(records)
    live_prices, price_source = fetch_latest_ashare_close_prices(tuple(df["代码"].tolist()))

    df["最新收盘价(元)"] = df.apply(
        lambda r: round(live_prices.get(r["代码"], r["参考价"]), 2), axis=1
    )
    df["持仓股数(万股)"] = (df["持仓股数_股"] / 1e4).round(2)
    df["最新市值(亿元)"] = ((df["持仓股数_股"] * df["最新收盘价(元)"]) / 1e8).round(2)
    df["本季度新增持仓股数(万股)"] = (df["本季度新增股数_股"] / 1e4).round(2)
    df["本季度新增市值(亿元)"] = ((df["本季度新增股数_股"] * df["最新收盘价(元)"]) / 1e8).round(2)

    out_cols = [
        "国家队名称",
        "A股名称",
        "代码",
        "持仓股数(万股)",
        "最新收盘价(元)",
        "最新市值(亿元)",
        "本季度新增持仓股数(万股)",
        "本季度新增市值(亿元)",
    ]
    return df[out_cols], report_period, f"{holding_source} · 行情：{price_source}"


def render_keyboard_zoom_chart(
    traces: List[Dict[str, object]],
    y_title: str,
    y_prefix: str = "",
    y_suffix: str = "",
    use_log_scale: bool = False,
    height: int = 510,
    chart_id: str = "equity_chart",
    common_real_marker: Dict[str, object] = None,
    rebase_on_zoom: bool = False,
    rebase_base: float = 10000.0,
) -> None:
    """
    渲染支持股票软件级键盘缩放的 Plotly 走势图：
    - ↑ 放大（聚焦右侧最新区间，并自动适配纵轴高低点）
    - ↓ 缩小（向外扩展时间窗口，直至全区间）
    - ← / → 左右平移时间窗口
    - R / Esc 一键恢复全区间
    - 缩放时若开启 rebase_on_zoom，则自动以当前可见区间起点为共同起点重新归一化对比
    """
    traces_json = json.dumps(traces, ensure_ascii=False)
    marker_json = json.dumps(common_real_marker or {}, ensure_ascii=False)
    config_json = json.dumps(
        {
            "chartId": chart_id,
            "yTitle": y_title,
            "yPrefix": y_prefix,
            "ySuffix": y_suffix,
            "useLog": use_log_scale,
            "height": height - 48,
            "rebaseOnZoom": rebase_on_zoom,
            "rebaseBase": float(rebase_base),
        },
        ensure_ascii=False,
    )

    html_code = f"""
    <!DOCTYPE html>
    <html>
    <head>
      <meta charset="utf-8" />
      <script src="https://cdn.plot.ly/plotly-2.32.0.min.js"></script>
      <style>
        html, body {{
          margin: 0;
          padding: 0;
          background: transparent;
          font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Noto Sans SC", sans-serif;
          overflow: hidden;
        }}
        .toolbar {{
          display: flex;
          align-items: center;
          justify-content: space-between;
          flex-wrap: wrap;
          gap: 8px;
          padding: 2px 6px 6px 6px;
          font-size: 12px;
          color: #475569;
        }}
        .toolbar-left {{
          display: flex;
          align-items: center;
          min-height: 22px;
        }}
        .rebase-badge {{
          display: none;
          align-items: center;
          gap: 4px;
          padding: 2px 8px;
          border-radius: 999px;
          background: #eff6ff;
          border: 1px solid #bfdbfe;
          color: #1d4ed8;
          font-size: 11px;
          font-weight: 600;
        }}
        .btn-group {{
          display: flex;
          align-items: center;
          gap: 4px;
          margin-left: auto;
        }}
        .zbtn {{
          border: 1px solid #cbd5e1;
          background: #ffffff;
          color: #334155;
          border-radius: 6px;
          padding: 3px 9px;
          font-size: 11px;
          font-weight: 600;
          cursor: pointer;
          transition: all 0.12s;
        }}
        .zbtn:hover {{
          background: #eff6ff;
          border-color: #3b82f6;
          color: #1d4ed8;
        }}
        #plot-container {{
          width: 100%;
          outline: none;
          border-radius: 8px;
        }}
      </style>
    </head>
    <body>
      <div class="toolbar">
        <div class="toolbar-left">
          <span id="rebase-badge" class="rebase-badge"></span>
        </div>
        <div class="btn-group">
          <button class="zbtn" id="btn-in" title="放大 (↑)">＋ 放大</button>
          <button class="zbtn" id="btn-out" title="缩小 (↓)">－ 缩小</button>
          <button class="zbtn" id="btn-reset" title="重置全区间 (R)">重置全区间</button>
        </div>
      </div>
      <div id="plot-container" tabindex="0"></div>

      <script>
        (function() {{
          const traces = {traces_json};
          const cfg = {config_json};
          const marker = {marker_json};
          const gd = document.getElementById('plot-container');

          // 备份每条曲线的原始 Y 值，便于缩放时按区间起点同一起点归一化
          const origYs = traces.map(tr => tr.y.slice());
          let currentYs = traces.map(tr => tr.y.slice());
          let isInternalUpdate = false;

          // 提取全部有效时间戳范围
          let fullMin = Infinity;
          let fullMax = -Infinity;
          const parsedX = traces.map(tr => tr.x.map(d => new Date(d).getTime()));
          parsedX.forEach(arr => {{
            if (arr.length) {{
              if (arr[0] < fullMin) fullMin = arr[0];
              if (arr[arr.length - 1] > fullMax) fullMax = arr[arr.length - 1];
            }}
          }});
          if (!isFinite(fullMin) || !isFinite(fullMax) || fullMax <= fullMin) {{
            fullMin = Date.now() - 86400000 * 365;
            fullMax = Date.now();
          }}

          // 构建“共同上市日（全真实数据起点）”坐标标注线与区间底纹
          const shapes = [];
          const annotations = [];
          if (marker && marker.date) {{
            const mMs = new Date(marker.date).getTime();
            if (isFinite(mMs) && mMs >= fullMin && mMs <= fullMax) {{
              const ratio = (fullMax > fullMin) ? (mMs - fullMin) / (fullMax - fullMin) : 0;
              const alignRight = ratio > 0.72;
              const bottomAnchor = ratio < 0.08 ? 'left' : (ratio > 0.92 ? 'right' : 'center');

              // 存在成立前基准替代段时，用浅暖色底纹区分左侧替代区间
              if (marker.hasProxyBefore && mMs > fullMin) {{
                shapes.push({{
                  type: 'rect',
                  xref: 'x',
                  yref: 'paper',
                  x0: new Date(fullMin).toISOString().slice(0, 10),
                  x1: marker.date,
                  y0: 0,
                  y1: 1,
                  fillcolor: 'rgba(245, 158, 11, 0.06)',
                  line: {{ width: 0 }},
                  layer: 'below'
                }});
              }}

              // 垂直虚线标注共同上市日
              shapes.push({{
                type: 'line',
                xref: 'x',
                yref: 'paper',
                x0: marker.date,
                x1: marker.date,
                y0: 0,
                y1: 1,
                line: {{ color: '#059669', width: 1.8, dash: 'dash' }}
              }});
              // 顶部标注气泡（回撤图曲线贴近顶部 0%，标注自动放到左下方空白区避免遮挡）
              const isDrawdownChart = (cfg.ySuffix === '%');
              annotations.push({{
                xref: 'x',
                yref: 'paper',
                x: marker.date,
                y: isDrawdownChart ? 0.11 : 0.99,
                xanchor: alignRight ? 'right' : 'left',
                yanchor: isDrawdownChart ? 'bottom' : 'top',
                xshift: alignRight ? -6 : 6,
                text: marker.label,
                showarrow: false,
                align: alignRight ? 'right' : 'left',
                bgcolor: 'rgba(236, 253, 245, 0.95)',
                bordercolor: '#10b981',
                borderwidth: 1,
                borderpad: 5,
                font: {{ size: 11, color: '#065f46' }}
              }});

              // X 轴底部高亮日期坐标标签
              annotations.push({{
                xref: 'x',
                yref: 'paper',
                x: marker.date,
                y: 0.0,
                xanchor: bottomAnchor,
                yanchor: 'bottom',
                text: '<b>' + marker.date + '</b>',
                showarrow: false,
                bgcolor: '#059669',
                borderpad: 3,
                font: {{ size: 10, color: '#ffffff' }}
              }});
            }}
          }}

          let curStart = fullMin;
          let curEnd = fullMax;
          const MIN_SPAN = 1000 * 60 * 60 * 24 * 35; // 最小缩放至约 5 周

          function computeRebasedYs(startMs) {{
            if (!cfg.rebaseOnZoom) return origYs;
            return origYs.map((ys, t) => {{
              const xs = parsedX[t];
              let baseVal = null;
              for (let i = 0; i < xs.length; i++) {{
                if (xs[i] >= startMs) {{
                  const v = ys[i];
                  if (v !== null && v !== undefined && isFinite(v) && v > 0) {{
                    baseVal = v;
                    break;
                  }}
                }}
              }}
              if (!baseVal) return ys.slice();
              return ys.map(v =>
                (v !== null && v !== undefined && isFinite(v))
                  ? Number(((v / baseVal) * cfg.rebaseBase).toFixed(2))
                  : null
              );
            }});
          }}

          function computeVisibleYRange(startMs, endMs, ysList) {{
            let yMin = Infinity;
            let yMax = -Infinity;
            const liveTraces = (gd && gd.data) ? gd.data : traces;
            for (let t = 0; t < liveTraces.length; t++) {{
              const tr = liveTraces[t];
              if (tr.visible === 'legendonly' || tr.visible === false) continue;
              const xs = parsedX[t];
              const ys = ysList[t];
              for (let i = 0; i < xs.length; i++) {{
                if (xs[i] >= startMs && xs[i] <= endMs) {{
                  const v = ys[i];
                  if (v !== null && v !== undefined && isFinite(v)) {{
                    if (cfg.useLog && v <= 0) continue;
                    if (v < yMin) yMin = v;
                    if (v > yMax) yMax = v;
                  }}
                }}
              }}
            }}
            if (!isFinite(yMin) || !isFinite(yMax)) return null;
            if (cfg.useLog) {{
              const lMin = Math.log10(yMin);
              const lMax = Math.log10(yMax);
              const pad = Math.max((lMax - lMin) * 0.08, 0.03);
              return [lMin - pad, lMax + pad];
            }} else {{
              const pad = Math.max((yMax - yMin) * 0.08, Math.abs(yMax) * 0.02 || 1);
              return [yMin - pad, yMax + pad];
            }}
          }}

          function updateChartForRange(newStart, newEnd, shouldSetXRange) {{
            curStart = Math.max(fullMin, Math.min(newStart, fullMax - MIN_SPAN));
            curEnd = Math.min(fullMax, Math.max(newEnd, curStart + MIN_SPAN));

            const isZoomedLeft = cfg.rebaseOnZoom && (curStart > fullMin + 86400000 * 2);
            currentYs = isZoomedLeft ? computeRebasedYs(curStart) : origYs;

            const badgeEl = document.getElementById('rebase-badge');
            if (badgeEl) {{
              if (isZoomedLeft) {{
                const startStr = new Date(curStart).toISOString().slice(0, 10);
                badgeEl.textContent =
                  '区间同起点：' + startStr + ' 起同按 ' + cfg.yPrefix + Math.round(cfg.rebaseBase).toLocaleString() + ' 计算';
                badgeEl.style.display = 'inline-flex';
              }} else {{
                badgeEl.style.display = 'none';
              }}
            }}

            const yRange = computeVisibleYRange(curStart, curEnd, currentYs);
            const update = {{}};
            if (shouldSetXRange) {{
              update['xaxis.range'] = [
                new Date(curStart).toISOString().slice(0, 10),
                new Date(curEnd).toISOString().slice(0, 10)
              ];
              update['xaxis.autorange'] = false;
            }}
            if (yRange) {{
              update['yaxis.range'] = yRange;
              update['yaxis.autorange'] = false;
            }}

            isInternalUpdate = true;
            const task = cfg.rebaseOnZoom
              ? Plotly.restyle(gd, {{ y: currentYs }}).then(() => Plotly.relayout(gd, update))
              : Plotly.relayout(gd, update);
            Promise.resolve(task).finally(() => {{
              setTimeout(() => {{ isInternalUpdate = false; }}, 0);
            }});
          }}

          function applyRange(newStart, newEnd) {{
            updateChartForRange(newStart, newEnd, true);
          }}

          function zoomIn() {{
            const span = curEnd - curStart;
            const newSpan = Math.max(MIN_SPAN, span * 0.72);
            applyRange(curEnd - newSpan, curEnd);
          }}

          function zoomOut() {{
            const span = curEnd - curStart;
            const fullSpan = fullMax - fullMin;
            const newSpan = Math.min(fullSpan, span / 0.72);
            let ns = curEnd - newSpan;
            let ne = curEnd;
            if (ns < fullMin) {{
              ns = fullMin;
              ne = Math.min(fullMax, fullMin + newSpan);
            }}
            applyRange(ns, ne);
          }}

          function pan(direction) {{
            const span = curEnd - curStart;
            const shift = span * 0.18 * direction;
            let ns = curStart + shift;
            let ne = curEnd + shift;
            if (ns < fullMin) {{
              ns = fullMin;
              ne = Math.min(fullMax, fullMin + span);
            }}
            if (ne > fullMax) {{
              ne = fullMax;
              ns = Math.max(fullMin, fullMax - span);
            }}
            applyRange(ns, ne);
          }}

          function resetZoom() {{
            applyRange(fullMin, fullMax);
          }}

          const layout = {{
            height: cfg.height,
            hovermode: 'x unified',
            template: 'plotly_white',
            margin: {{ l: 82, r: 16, t: 88, b: 30 }},
            shapes: shapes,
            annotations: annotations,
            legend: {{
              orientation: 'h',
              yanchor: 'bottom',
              y: 1.16,
              xanchor: 'left',
              x: 0
            }},
            xaxis: {{
              type: 'date',
              rangeselector: {{
                y: 1.02,
                yanchor: 'bottom',
                x: 0,
                xanchor: 'left',
                buttons: [
                  {{ count: 6, label: '6M', step: 'month', stepmode: 'backward' }},
                  {{ count: 1, label: '1Y', step: 'year', stepmode: 'backward' }},
                  {{ count: 3, label: '3Y', step: 'year', stepmode: 'backward' }},
                  {{ count: 5, label: '5Y', step: 'year', stepmode: 'backward' }},
                  {{ count: 10, label: '10Y', step: 'year', stepmode: 'backward' }},
                  {{ step: 'all', label: '全部' }}
                ],
                bgcolor: '#f8fafc',
                activecolor: '#dbeafe',
                font: {{ size: 11 }}
              }}
            }},
            yaxis: {{
              title: {{
                text: cfg.yTitle,
                standoff: 14,
                font: {{ size: 12, color: '#475569' }}
              }},
              automargin: true,
              type: cfg.useLog ? 'log' : 'linear',
              tickprefix: cfg.yPrefix,
              ticksuffix: cfg.ySuffix,
              tickformat: cfg.yPrefix === '$' ? ',.0f' : '.1f',
              gridcolor: '#f1f5f9'
            }}
          }};

          let hasPlotted = false;
          function initPlotIfVisible() {{
            if (gd.clientWidth <= 0) return;
            if (!hasPlotted) {{
              hasPlotted = true;
              Plotly.newPlot(gd, traces, layout, {{
                responsive: true,
                scrollZoom: true,
                displaylogo: false,
                modeBarButtonsToRemove: ['lasso2d', 'select2d']
              }}).then(() => {{
                gd.on('plotly_relayout', function(ev) {{
                  if (isInternalUpdate) return;
                  if (ev['xaxis.autorange'] === true) {{
                    updateChartForRange(fullMin, fullMax, false);
                    return;
                  }}
                  const r0 = ev['xaxis.range[0]'] || (ev['xaxis.range'] && ev['xaxis.range'][0]);
                  const r1 = ev['xaxis.range[1]'] || (ev['xaxis.range'] && ev['xaxis.range'][1]);
                  if (r0 && r1) {{
                    updateChartForRange(new Date(r0).getTime(), new Date(r1).getTime(), false);
                  }}
                }});
              }});
            }} else {{
              Plotly.Plots.resize(gd);
            }}
          }}

          initPlotIfVisible();
          if (typeof ResizeObserver !== 'undefined') {{
            const ro = new ResizeObserver(() => initPlotIfVisible());
            ro.observe(gd);
          }}
          window.addEventListener('resize', initPlotIfVisible);

          document.getElementById('btn-in').addEventListener('click', zoomIn);
          document.getElementById('btn-out').addEventListener('click', zoomOut);
          document.getElementById('btn-reset').addEventListener('click', resetZoom);

          function handleKeyDown(e) {{
            const tag = (e.target && e.target.tagName) ? e.target.tagName.toUpperCase() : '';
            if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || (e.target && e.target.isContentEditable)) {{
              return;
            }}
            if (window.frameElement && window.frameElement.offsetParent === null) {{
              return;
            }}
            if (e.key === 'ArrowUp') {{
              e.preventDefault();
              zoomIn();
            }} else if (e.key === 'ArrowDown') {{
              e.preventDefault();
              zoomOut();
            }} else if (e.key === 'ArrowLeft') {{
              e.preventDefault();
              pan(-1);
            }} else if (e.key === 'ArrowRight') {{
              e.preventDefault();
              pan(1);
            }} else if (e.key === 'r' || e.key === 'R' || e.key === 'Escape') {{
              resetZoom();
            }}
          }}

          window.addEventListener('keydown', handleKeyDown);

          try {{
            const parentDoc = window.parent.document;
            const keyName = '__plotlyZoomHandler_' + cfg.chartId;
            if (window.parent[keyName]) {{
              parentDoc.removeEventListener('keydown', window.parent[keyName]);
            }}
            window.parent[keyName] = handleKeyDown;
            parentDoc.addEventListener('keydown', handleKeyDown);
          }} catch (err) {{
          }}
        }})();
      </script>
    </body>
    </html>
    """
    components.html(html_code, height=height, scrolling=False)


# =============================================================================
# 3. 雅虎财经实时数据拉取（带 1 小时缓存与多版本兼容处理）
# =============================================================================
@st.cache_data(ttl=3600, show_spinner=False)
def fetch_adjusted_prices(
    tickers: Tuple[str, ...],
    start_date: dt.date,
    end_date: dt.date,
) -> Tuple[pd.DataFrame, List[str]]:
    """
    批量拉取复权收盘价（auto_adjust=True，含股息再投资总回报）。
    返回：(价格DataFrame, 拉取失败或无数据的代码列表)
    """
    unique_tickers = list(dict.fromkeys(tickers))
    if not unique_tickers:
        return pd.DataFrame(), []

    query_start = start_date - dt.timedelta(days=10)
    query_end = end_date + dt.timedelta(days=2)

    try:
        raw = yf.download(
            tickers=unique_tickers,
            start=query_start.strftime("%Y-%m-%d"),
            end=query_end.strftime("%Y-%m-%d"),
            auto_adjust=True,
            progress=False,
            threads=True,
        )
    except Exception as exc:
        raise RuntimeError(f"雅虎财经接口请求失败：{exc}") from exc

    if raw is None or raw.empty:
        return pd.DataFrame(), unique_tickers

    if isinstance(raw.columns, pd.MultiIndex):
        if "Close" in raw.columns.get_level_values(0):
            prices = raw["Close"].copy()
        elif "Adj Close" in raw.columns.get_level_values(0):
            prices = raw["Adj Close"].copy()
        else:
            prices = raw.xs(raw.columns.get_level_values(0)[0], axis=1, level=0).copy()
    else:
        col_name = "Close" if "Close" in raw.columns else raw.columns[0]
        prices = raw[[col_name]].copy()
        prices.columns = [unique_tickers[0]]

    if getattr(prices.index, "tz", None) is not None:
        prices.index = prices.index.tz_localize(None)
    prices.index = pd.to_datetime(prices.index)
    prices = prices.sort_index()

    missing_tickers = []
    valid_cols = []
    for t in unique_tickers:
        if t not in prices.columns or prices[t].dropna().empty:
            missing_tickers.append(t)
        else:
            valid_cols.append(t)

    prices = prices[valid_cols].dropna(how="all")
    return prices, missing_tickers


# =============================================================================
# 4. 核心回测与指标计算引擎
# =============================================================================
def get_rebalance_flags(dates: pd.DatetimeIndex, freq_code: str) -> np.ndarray:
    """
    根据调仓频率生成布尔数组：True 表示在该期开盘/期初执行再平衡。
    """
    n = len(dates)
    flags = np.zeros(n, dtype=bool)
    if freq_code == "none" or n <= 1:
        return flags

    if freq_code == "weekly":
        prev_keys = [(d.isocalendar().year, d.isocalendar().week) for d in dates]
    elif freq_code == "monthly":
        prev_keys = [(d.year, d.month) for d in dates]
    elif freq_code == "quarterly":
        prev_keys = [(d.year, (d.month - 1) // 3) for d in dates]
    elif freq_code == "semi":
        prev_keys = [(d.year, 0 if d.month <= 6 else 1) for d in dates]
    elif freq_code == "annual":
        prev_keys = [d.year for d in dates]
    else:
        return flags

    for i in range(1, n):
        if prev_keys[i] != prev_keys[i - 1]:
            flags[i] = True
    return flags


def run_portfolio_backtest(
    prices_raw: pd.DataFrame,
    port_weights: Dict[str, float],
    benchmarks: List[str],
    start_date: dt.date,
    end_date: dt.date,
    sample_freq: str,
    rebalance_freq: str,
    align_mode: str,
    initial_capital: float,
    rf_rate_pct: float,
) -> Dict[str, object]:
    """
    执行完整的组合与基准回测，返回净值曲线、回撤序列、核心指标与年度收益表。
    """
    port_tickers = list(port_weights.keys())
    all_tickers = list(dict.fromkeys(port_tickers + benchmarks))

    if sample_freq == "W":
        df_px = prices_raw[all_tickers].resample("W-FRI").last()
        periods_per_year = 52.0
    else:
        df_px = prices_raw[all_tickers].copy()
        periods_per_year = 252.0

    for col in all_tickers:
        first_px_idx = df_px[col].first_valid_index()
        if first_px_idx is not None:
            df_px.loc[first_px_idx:, col] = df_px.loc[first_px_idx:, col].ffill()

    rets = df_px.pct_change(fill_method=None)

    rets = rets.loc[
        (rets.index >= pd.Timestamp(start_date))
        & (rets.index <= pd.Timestamp(end_date))
    ].copy()

    first_valid_dates = {}
    port_first_ts: Dict[str, pd.Timestamp] = {}
    for t in all_tickers:
        valid_series = rets[t].dropna()
        if not valid_series.empty:
            first_ts = valid_series.index[0]
            first_valid_dates[t] = first_ts.strftime("%Y-%m-%d")
            if t in port_tickers:
                port_first_ts[t] = first_ts
        else:
            first_valid_dates[t] = "无数据"

    primary_bench = benchmarks[0] if benchmarks else None
    proxy_notes: List[str] = []

    if align_mode == "proxy" and primary_bench is not None and primary_bench in rets.columns:
        rets = rets[rets[primary_bench].notna()].copy()
        for t in all_tickers:
            if t == primary_bench:
                continue
            first_real = port_first_ts.get(t) if t in port_tickers else rets[t].first_valid_index()
            if first_real is not None:
                pre_launch_mask = (rets.index < first_real) & rets[t].isna()
            else:
                pre_launch_mask = rets[t].isna()

            if pre_launch_mask.any():
                missing_count = int(pre_launch_mask.sum())
                rets.loc[pre_launch_mask, t] = rets.loc[pre_launch_mask, primary_bench]
                if t in port_tickers:
                    proxy_notes.append(
                        f"仅 **{t}**（占 **{port_weights[t]*100:.1f}%** 仓位）在 `{first_valid_dates[t]}` 上市前共 {missing_count} 期由 **{primary_bench}** 替代"
                    )
            rets[t] = rets[t].fillna(0.0)
    else:
        rets = rets.dropna(subset=all_tickers).copy()

    if len(rets) < 2:
        raise ValueError("所选时间区间内有效交易数据不足（少于 2 期），请调宽日期或更换标的。")

    dates = rets.index
    n = len(dates)

    common_real_ts = max(port_first_ts.values()) if port_first_ts else dates[0]
    if common_real_ts < dates[0]:
        common_real_ts = dates[0]
    common_real_date = common_real_ts.strftime("%Y-%m-%d")
    common_real_tickers = [
        t for t, ts in port_first_ts.items() if ts == common_real_ts
    ]
    has_proxy_before = (align_mode == "proxy") and (common_real_ts > dates[0])

    rebal_flags = get_rebalance_flags(dates, rebalance_freq)
    sleeves = {t: initial_capital * port_weights[t] for t in port_tickers}

    port_equity = np.zeros(n, dtype=float)
    port_rets = np.zeros(n, dtype=float)
    prev_val = initial_capital

    for i in range(n):
        if rebal_flags[i]:
            cur_total = sum(sleeves.values())
            for t in port_tickers:
                sleeves[t] = cur_total * port_weights[t]

        new_total = 0.0
        for t in port_tickers:
            r = float(rets.iloc[i][t])
            sleeves[t] *= 1.0 + r
            new_total += sleeves[t]

        port_equity[i] = new_total
        port_rets[i] = (new_total / prev_val) - 1.0
        prev_val = new_total

    equity_df = pd.DataFrame(index=dates)
    ret_df = pd.DataFrame(index=dates)

    equity_df["自定义组合"] = port_equity
    ret_df["自定义组合"] = port_rets

    for t in all_tickers:
        r_arr = rets[t].to_numpy(dtype=float)
        equity_df[t] = initial_capital * np.cumprod(1.0 + r_arr)
        ret_df[t] = r_arr

    drawdown_df = pd.DataFrame(index=dates)
    metrics: Dict[str, Dict[str, float]] = {}

    years_span = max((dates[-1] - dates[0]).days / 365.25, 1.0 / periods_per_year)

    for col in equity_df.columns:
        eq = equity_df[col].to_numpy(dtype=float)
        r_series = ret_df[col].to_numpy(dtype=float)

        eq_with_start = np.concatenate(([initial_capital], eq))
        running_peak = np.maximum.accumulate(eq_with_start)[1:]
        dd = (eq / running_peak - 1.0) * 100.0
        drawdown_df[col] = dd

        final_val = float(eq[-1])
        total_ret_pct = (final_val / initial_capital - 1.0) * 100.0
        cagr_pct = ((final_val / initial_capital) ** (1.0 / years_span) - 1.0) * 100.0
        max_dd_pct = float(np.min(dd))
        ann_vol_pct = float(np.std(r_series, ddof=1) * np.sqrt(periods_per_year) * 100.0)
        sharpe = (cagr_pct - rf_rate_pct) / ann_vol_pct if ann_vol_pct > 1e-9 else 0.0
        calmar = cagr_pct / abs(max_dd_pct) if abs(max_dd_pct) > 1e-9 else 0.0

        metrics[col] = {
            "final_val": final_val,
            "total_ret": total_ret_pct,
            "cagr": cagr_pct,
            "max_dd": max_dd_pct,
            "ann_vol": ann_vol_pct,
            "sharpe": sharpe,
            "calmar": calmar,
        }

    annual_df = (1.0 + ret_df).groupby(ret_df.index.year).prod() - 1.0
    annual_df = annual_df * 100.0
    annual_df.index = annual_df.index.astype(str)

    corr_df = ret_df[port_tickers].corr() if len(port_tickers) >= 2 else pd.DataFrame()

    return {
        "dates": dates,
        "years_span": years_span,
        "equity_df": equity_df,
        "ret_df": ret_df,
        "drawdown_df": drawdown_df,
        "metrics": metrics,
        "annual_df": annual_df,
        "corr_df": corr_df,
        "proxy_notes": proxy_notes,
        "first_valid_dates": first_valid_dates,
        "common_real_date": common_real_date,
        "common_real_tickers": common_real_tickers,
        "has_proxy_before": has_proxy_before,
    }


# =============================================================================
# 5. 侧边栏：组合配置与回测参数
# =============================================================================
if "portfolio_df" not in st.session_state:
    st.session_state.portfolio_df = pd.DataFrame(
        PRESETS["四合一美股 ETF (SPMO/MOAT/IWY/SCHD)"]
    )


def _upsert_portfolio_ticker(base_df: pd.DataFrame, ticker: str, weight: float) -> pd.DataFrame:
    """将选中的标的加入组合（若已存在则更新其权重）。"""
    df = base_df.copy()
    t_clean = ticker.strip().upper()
    if not t_clean:
        return df
    mask = df["代码"].astype(str).str.strip().str.upper() == t_clean
    if mask.any():
        df.loc[mask, "权重(%)"] = float(weight)
    else:
        new_row = pd.DataFrame([{"代码": t_clean, "权重(%)": float(weight)}])
        df = pd.concat([df, new_row], ignore_index=True)
    return df


with st.sidebar:
    st.title("⚙️ 组合回测配置")

    selected_preset = st.selectbox(
        "快速载入经典组合模板",
        options=["（自定义编辑）"] + list(PRESETS.keys()),
        index=0,
    )
    if selected_preset != "（自定义编辑）":
        if st.button("应用此模板", use_container_width=True):
            st.session_state.portfolio_df = pd.DataFrame(PRESETS[selected_preset])
            st.rerun()

    st.markdown("##### 1. 搜索并添加标的（支持拼音首字母）")

    with st.spinner("正在载入全A股ETF与正PE-TTM A股列表..."):
        ashare_data = load_full_ashare_catalog()

    dynamic_name_map: Dict[str, str] = dict(TICKER_NAME_MAP)
    for code, name, _, _ in ashare_data["etfs"]:
        dynamic_name_map.setdefault(code, name)
    for code, name, _, _ in ashare_data["stocks"]:
        dynamic_name_map.setdefault(code, name)

    global_only_options = [
        f"{code} | {name} [{pinyin}]"
        for code, name, pinyin in STOCK_CATALOG
        if not code.endswith((".SS", ".SZ"))
    ]
    a_etf_options = [rec[3] for rec in ashare_data["etfs"]]
    a_stock_options = [rec[3] for rec in ashare_data["stocks"]]

    if not a_etf_options and not a_stock_options:
        all_options = CATALOG_OPTIONS
        st.caption("⚠️ 海外云端拉取受限，暂用内置字典（下方可直接输 6 位 A 股代码添加）。")
    else:
        all_options = global_only_options + a_etf_options + a_stock_options
        st.caption(
            f"数据源：**{ashare_data.get('source', '实时')}** · "
            f"A股ETF **{ashare_data['etf_count']}** 只 · "
            f"正PE A股 **{ashare_data['stock_count']}** 只"
        )

    col_scope, col_ref = st.columns([3.2, 1])
    with col_scope:
        search_scope = st.selectbox(
            "搜索范围筛选",
            options=["全部市场", "A股 (PE-TTM > 0)", "全A股 ETF", "美股 / 港股 / 全球热门"],
            index=0,
            label_visibility="collapsed",
        )
    with col_ref:
        if st.button("🔄", help="重新拉取最新全A股ETF与PE-TTM>0股票列表", use_container_width=True):
            load_full_ashare_catalog.clear()
            st.rerun()

    if search_scope == "A股 (PE-TTM > 0)":
        active_options = a_stock_options if a_stock_options else [
            opt for opt in CATALOG_OPTIONS if ".SS" in opt or ".SZ" in opt
        ]
    elif search_scope == "全A股 ETF":
        active_options = a_etf_options if a_etf_options else [
            opt for opt in CATALOG_OPTIONS if "ETF" in opt and (".SS" in opt or ".SZ" in opt)
        ]
    elif search_scope == "美股 / 港股 / 全球热门":
        active_options = global_only_options
    else:
        active_options = all_options

    selected_catalog = st.selectbox(
        "下拉搜索（输入代码 / 中文 / 拼音首字母）",
        options=active_options,
        index=None,
        placeholder="如输入 gzmt / ndsd / 510300 / kczz / NVDA ...",
        help="支持按 6 位代码、中文名称或拼音首字母即时筛选；A股个股已自动过滤为当前 PE-TTM > 0。",
    )
    col_add_w, col_add_btn = st.columns([1, 1.3])
    with col_add_w:
        add_weight = st.number_input(
            "添加权重(%)",
            min_value=1.0,
            max_value=100.0,
            value=25.0,
            step=5.0,
            label_visibility="collapsed",
        )
    with col_add_btn:
        add_clicked = st.button("➕ 加入组合", use_container_width=True, disabled=selected_catalog is None)

    with st.expander("🔍 没找到？联网搜索或直输 6 位 A 股代码"):
        remote_q = st.text_input(
            "输入代码或英文名（支持直输 6 位 A 股代码）",
            placeholder="如 600036 / 159915 / Berkshire",
            key="remote_search_input",
        )
        remote_choice = None
        if remote_q.strip():
            auto_a = _to_yahoo_a_ticker(remote_q.strip())
            if auto_a:
                st.caption(f"已自动识别为 A 股代码：**{auto_a}**，可直接点击下方加入组合。")
                remote_choice = auto_a
            else:
                remote_hits = search_yahoo_symbols(remote_q)
                if remote_hits:
                    hit_map = {lbl: sym for sym, lbl in remote_hits}
                    picked_lbl = st.selectbox(
                        "选择联网匹配结果",
                        options=list(hit_map.keys()),
                        key="remote_search_select",
                    )
                    remote_choice = hit_map[picked_lbl]
                else:
                    st.caption("未匹配到结果，可直接点击下方按您输入的代码强制添加。")
                    remote_choice = remote_q.strip().upper()
        remote_add_clicked = st.button(
            "➕ 添加搜索标的",
            use_container_width=True,
            disabled=not remote_choice,
        )

    st.markdown("##### 2. 当前持仓列表与权重微调")
    st.caption("双击权重可直接修改，勾选行首并按 `Delete` 可删除标的。")

    edited_df = st.data_editor(
        st.session_state.portfolio_df,
        num_rows="dynamic",
        use_container_width=True,
        hide_index=True,
        column_config={
            "代码": st.column_config.TextColumn(
                "代码 (Ticker)",
                help="输入雅虎财经代码，如 SPMO, NVDA, 0700.HK, 510300.SS",
                required=True,
            ),
            "权重(%)": st.column_config.NumberColumn(
                "权重 (%)",
                min_value=0.0,
                max_value=100.0,
                step=5.0,
                format="%.1f",
                required=True,
            ),
        },
        key="portfolio_editor",
    )

    if add_clicked and selected_catalog:
        picked_code = selected_catalog.split(" | ")[0].strip()
        st.session_state.portfolio_df = _upsert_portfolio_ticker(edited_df, picked_code, add_weight)
        st.rerun()

    if remote_add_clicked and remote_choice:
        st.session_state.portfolio_df = _upsert_portfolio_ticker(edited_df, remote_choice, add_weight)
        st.rerun()

    cleaned_weights: Dict[str, float] = {}
    for _, row in edited_df.iterrows():
        raw_ticker = str(row.get("代码", "")).strip().upper()
        raw_w = row.get("权重(%)", 0.0)
        if raw_ticker and pd.notna(raw_w) and float(raw_w) > 0:
            cleaned_weights[raw_ticker] = cleaned_weights.get(raw_ticker, 0.0) + float(raw_w)

    raw_weight_sum = sum(cleaned_weights.values())
    if raw_weight_sum <= 0:
        st.error("请至少保留 1 个权重大于 0 的有效标的。")
    elif abs(raw_weight_sum - 100.0) > 0.01:
        st.warning(f"当前权重合计 **{raw_weight_sum:.1f}%**，回测将自动按比例归一化至 100%。")
    else:
        st.success("当前权重合计 100.0%")

    st.divider()
    st.markdown("##### 3. 对比基准与回测区间")

    bench_input = st.text_input(
        "对比基准代码（英文逗号分隔）",
        value="SPY, QQQ",
        help="第一个基准将作为“成立前替代模式”的默认替代标的。",
    )
    benchmarks = [
        b.strip().upper() for b in bench_input.split(",") if b.strip()
    ]

    today = dt.date.today()
    default_start = dt.date(today.year - 10, 1, 1)
    col_d1, col_d2 = st.columns(2)
    with col_d1:
        start_date = st.date_input("开始日期", value=default_start, min_value=dt.date(1995, 1, 1), max_value=today)
    with col_d2:
        end_date = st.date_input("结束日期", value=today, min_value=start_date, max_value=today)

    align_choice = st.radio(
        "新上市标的（历史缺失段）处理方式",
        options=["成立前由第1基准替代（适合长周期）", "共同上市日对齐（全真实数据）"],
        index=0,
    )
    align_mode = "proxy" if align_choice.startswith("成立前") else "intersection"

    st.divider()
    st.markdown("##### 4. 资金与调仓规则")

    initial_capital = st.number_input(
        "初始投入本金",
        min_value=100.0,
        max_value=100_000_000.0,
        value=10000.0,
        step=1000.0,
    )

    rebal_label_map = {
        "每半年再平衡": "semi",
        "每年再平衡": "annual",
        "每季度再平衡": "quarterly",
        "每月再平衡": "monthly",
        "每周再平衡": "weekly",
        "买入并持有（不调仓）": "none",
    }
    rebal_label = st.selectbox("调仓频率", options=list(rebal_label_map.keys()), index=0)
    rebalance_freq = rebal_label_map[rebal_label]

    freq_label = st.radio("行情采样精度", options=["周线 (W-FRI，推荐)", "日线 (1D)"], horizontal=True)
    sample_freq = "W" if freq_label.startswith("周线") else "D"

    rf_rate_pct = st.number_input("无风险利率 (%，用于夏普比率)", min_value=0.0, max_value=10.0, value=2.0, step=0.25)

# =============================================================================
# 6. 主界面标题与执行回测
# =============================================================================
st.markdown(
    """
    <div class="app-header">
      <div class="app-header-row">
        <div class="app-title">📈 全球股票 / ETF 组合实时回测看板</div>
        <span class="author-badge"><span class="author-badge-dot"></span>by 功德+1</span>
      </div>
      <p class="app-subtitle">实时拉取 Yahoo Finance 复权历史行情（含股息再投资），自由组合任意标的并与大盘基准对比。</p>
    </div>
    """,
    unsafe_allow_html=True,
)

if raw_weight_sum <= 0:
    st.info("请在左侧边栏输入至少 1 个股票或 ETF 代码及权重。")
    st.stop()

norm_weights = {t: w / raw_weight_sum for t, w in cleaned_weights.items()}
all_query_tickers = tuple(dict.fromkeys(list(norm_weights.keys()) + benchmarks))

with st.spinner("正在从 Yahoo Finance 实时拉取复权历史行情并计算回测..."):
    try:
        prices_df, missing_tickers = fetch_adjusted_prices(all_query_tickers, start_date, end_date)
    except Exception as exc:
        st.error(f"数据获取失败：{exc}")
        st.stop()

if missing_tickers:
    st.warning(
        f"以下标的在所选区间内未找到有效数据，已自动忽略：{', '.join(missing_tickers)}。"
        "（提示：港股需加 `.HK`，上交所加 `.SS`，深交所加 `.SZ`）"
    )

valid_port_weights = {t: w for t, w in norm_weights.items() if t in prices_df.columns}
valid_benchmarks = [b for b in benchmarks if b in prices_df.columns]

if not valid_port_weights:
    st.error("组合中没有任何有效标的具备历史行情数据，请检查代码拼写。")
    st.stop()

v_sum = sum(valid_port_weights.values())
valid_port_weights = {t: w / v_sum for t, w in valid_port_weights.items()}

try:
    res = run_portfolio_backtest(
        prices_raw=prices_df,
        port_weights=valid_port_weights,
        benchmarks=valid_benchmarks,
        start_date=start_date,
        end_date=end_date,
        sample_freq=sample_freq,
        rebalance_freq=rebalance_freq,
        align_mode=align_mode,
        initial_capital=initial_capital,
        rf_rate_pct=rf_rate_pct,
    )
except Exception as exc:
    st.error(f"回测计算出错：{exc}")
    st.stop()

# =============================================================================
# 7. 回测区间提示与核心 KPI 卡片
# =============================================================================
actual_start = res["dates"][0].strftime("%Y-%m-%d")
actual_end = res["dates"][-1].strftime("%Y-%m-%d")
weight_summary = " · ".join([f"{t} {w*100:.1f}%" for t, w in valid_port_weights.items()])
common_real_date = res["common_real_date"]
common_real_tickers = res["common_real_tickers"]
has_proxy_before = res["has_proxy_before"]
limiting_str = "/".join(common_real_tickers) if common_real_tickers else ""

info_msg = (
    f"**实际回测区间：** `{actual_start}` 至 `{actual_end}`（共 **{len(res['dates'])}** 期 / **{res['years_span']:.2f}** 年） | "
    f"**共同上市日（全真实数据起点）：** `{common_real_date}`"
    + (f"（由 {limiting_str} 决定）" if has_proxy_before and limiting_str else "（全程100%真实数据）")
    + f" | **调仓方式：** {rebal_label} | **当前仓位：** {weight_summary}"
)
if res["proxy_notes"]:
    info_msg += "\n\n**成立前替代说明：** " + "；".join(res["proxy_notes"]) + "（其余已上市标的均严格按自身真实走势计算）。"
st.info(info_msg)

if has_proxy_before:
    marker_label = (
        f"<b>📍 共同上市日（右侧全真实数据）</b><br>"
        f"{common_real_date} · {limiting_str} 上市后无替代"
    )
else:
    marker_label = f"<b>📍 共同上市起点（全程全真实数据）</b><br>{common_real_date}"

common_real_marker = {
    "date": common_real_date,
    "label": marker_label,
    "hasProxyBefore": has_proxy_before,
}

port_m = res["metrics"]["自定义组合"]
bench_m = res["metrics"][valid_benchmarks[0]] if valid_benchmarks else None
b_name = valid_benchmarks[0] if valid_benchmarks else ""

c1, c2, c3, c4, c5 = st.columns(5)
with c1:
    delta_val = f"vs {b_name}: {port_m['final_val'] - bench_m['final_val']:+,.0f}" if bench_m else None
    st.metric("组合期末总资产", f"${port_m['final_val']:,.0f}", delta=delta_val)
with c2:
    delta_ret = f"vs {b_name}: {port_m['total_ret'] - bench_m['total_ret']:+.2f}%" if bench_m else None
    st.metric("累计总收益率", f"{port_m['total_ret']:+.2f}%", delta=delta_ret)
with c3:
    delta_cagr = f"vs {b_name}: {port_m['cagr'] - bench_m['cagr']:+.2f}%" if bench_m else None
    st.metric("年化收益率 (CAGR)", f"{port_m['cagr']:.2f}%", delta=delta_cagr)
with c4:
    delta_mdd = f"vs {b_name}: {port_m['max_dd'] - bench_m['max_dd']:+.2f}%" if bench_m else None
    st.metric("区间最大回撤", f"{port_m['max_dd']:.2f}%", delta=delta_mdd)
with c5:
    delta_sh = f"vs {b_name}: {port_m['sharpe'] - bench_m['sharpe']:+.2f}" if bench_m else None
    st.metric("夏普比率 (Sharpe)", f"{port_m['sharpe']:.2f}", delta=delta_sh)

# =============================================================================
# 8. 可视化交互图表区（5 个标签页）
# =============================================================================
PALETTE = [
    "#1e3a8a", "#10b981", "#f97316", "#d97706", "#7c3aed",
    "#e11d48", "#0891b2", "#4f46e5", "#0d9488", "#be123c",
]
bench_colors = ["#10b981", "#f97316", "#64748b", "#0ea5e9"]

tab_eq, tab_dd, tab_annual, tab_struct, tab_nt = st.tabs(
    [
        "📈 累计净值走势",
        "📉 动态回撤曲线",
        "📊 年度收益与明细",
        "🧩 仓位与相关性分析",
        "🏛️ 国家队季度持仓",
    ]
)

# --- Tab 1: 累计净值走势图 ---
with tab_eq:
    col_opt1, col_opt2 = st.columns([2, 1])
    with col_opt1:
        show_constituents = st.checkbox("在主图中叠加显示各成分股/ETF 独立净值曲线", value=False)
    with col_opt2:
        use_log_scale = st.toggle("启用对数坐标 (Log Scale)", value=False)

    eq_df = res["equity_df"]
    x_dates = [d.strftime("%Y-%m-%d") for d in eq_df.index]

    eq_traces: List[Dict[str, object]] = [
        {
            "type": "scatter",
            "mode": "lines",
            "name": "自定义组合",
            "x": x_dates,
            "y": [round(float(v), 2) if pd.notna(v) else None for v in eq_df["自定义组合"]],
            "line": {"color": "#1e3a8a", "width": 2.8},
            "hovertemplate": "<b>自定义组合</b>: $%{y:,.0f}<extra></extra>",
        }
    ]

    for idx, b in enumerate(valid_benchmarks):
        b_label = f"基准: {b}" + (f" ({dynamic_name_map[b]})" if b in dynamic_name_map else "")
        eq_traces.append(
            {
                "type": "scatter",
                "mode": "lines",
                "name": b_label,
                "x": x_dates,
                "y": [round(float(v), 2) if pd.notna(v) else None for v in eq_df[b]],
                "line": {
                    "color": bench_colors[idx % len(bench_colors)],
                    "width": 2.0,
                    "dash": "solid",
                },
                "hovertemplate": f"<b>{b}</b>: $%{{y:,.0f}}<extra></extra>",
            }
        )

    if show_constituents:
        for idx, t in enumerate(valid_port_weights.keys()):
            if t in valid_benchmarks:
                continue
            eq_traces.append(
                {
                    "type": "scatter",
                    "mode": "lines",
                    "name": t,
                    "x": x_dates,
                    "y": [round(float(v), 2) if pd.notna(v) else None for v in eq_df[t]],
                    "line": {"color": PALETTE[(idx + 3) % len(PALETTE)], "width": 1.4},
                    "opacity": 0.82,
                    "hovertemplate": f"<b>{t}</b>: $%{{y:,.0f}}<extra></extra>",
                }
            )

    render_keyboard_zoom_chart(
        traces=eq_traces,
        y_title="资产总值 ($)",
        y_prefix="$",
        y_suffix="",
        use_log_scale=use_log_scale,
        height=520,
        chart_id="equity_chart",
        common_real_marker=common_real_marker,
        rebase_on_zoom=True,
        rebase_base=float(initial_capital),
    )

# --- Tab 2: 动态回撤曲线 ---
with tab_dd:
    dd_df = res["drawdown_df"]
    x_dd_dates = [d.strftime("%Y-%m-%d") for d in dd_df.index]
    dd_traces: List[Dict[str, object]] = [
        {
            "type": "scatter",
            "mode": "lines",
            "name": "自定义组合",
            "x": x_dd_dates,
            "y": [round(float(v), 2) if pd.notna(v) else None for v in dd_df["自定义组合"]],
            "fill": "tozeroy",
            "fillcolor": "rgba(30, 58, 138, 0.12)",
            "line": {"color": "#1e3a8a", "width": 2.4},
            "hovertemplate": "<b>自定义组合</b>: %{y:.2f}%<extra></extra>",
        }
    ]
    for idx, b in enumerate(valid_benchmarks):
        dd_traces.append(
            {
                "type": "scatter",
                "mode": "lines",
                "name": f"基准: {b}",
                "x": x_dd_dates,
                "y": [round(float(v), 2) if pd.notna(v) else None for v in dd_df[b]],
                "line": {
                    "color": bench_colors[idx % len(bench_colors)],
                    "width": 1.8,
                    "dash": "solid",
                },
                "hovertemplate": f"<b>{b}</b>: %{{y:.2f}}%<extra></extra>",
            }
        )

    render_keyboard_zoom_chart(
        traces=dd_traces,
        y_title="回撤幅度 (%)",
        y_prefix="",
        y_suffix="%",
        use_log_scale=False,
        height=460,
        chart_id="drawdown_chart",
        common_real_marker=common_real_marker,
        rebase_on_zoom=False,
    )

# --- Tab 3: 年度收益率与完整绩效表 ---
with tab_annual:
    ann_df = res["annual_df"]
    bar_cols = ["自定义组合"] + valid_benchmarks

    fig_bar = go.Figure()
    bar_colors = ["#1e3a8a", "#10b981", "#f97316", "#64748b"]
    for idx, col in enumerate(bar_cols):
        fig_bar.add_trace(
            go.Bar(
                x=ann_df.index,
                y=ann_df[col],
                name=col,
                marker_color=bar_colors[idx % len(bar_colors)],
                hovertemplate=f"<b>{col}</b>: %{{y:+.2f}}%<extra></extra>",
            )
        )
    fig_bar.update_layout(
        barmode="group",
        height=380,
        template="plotly_white",
        margin=dict(l=10, r=10, t=30, b=10),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        yaxis=dict(title="年度收益率 (%)", ticksuffix="%"),
    )
    st.plotly_chart(fig_bar, use_container_width=True)

    st.markdown("##### 综合风险收益指标对比表")
    summary_rows = []
    for col, m in res["metrics"].items():
        summary_rows.append(
            {
                "标的 / 组合": col,
                "期末资产 ($)": f"${m['final_val']:,.0f}",
                "累计总收益 (%)": f"{m['total_ret']:+.2f}%",
                "年化收益 CAGR (%)": f"{m['cagr']:.2f}%",
                "最大回撤 (%)": f"{m['max_dd']:.2f}%",
                "年化波动率 (%)": f"{m['ann_vol']:.2f}%",
                "夏普比率": f"{m['sharpe']:.2f}",
                "卡玛比率": f"{m['calmar']:.2f}",
            }
        )
    st.dataframe(pd.DataFrame(summary_rows), use_container_width=True, hide_index=True)

    st.markdown("##### 历年收益率明细表 (%)")
    formatted_ann = ann_df.map(lambda v: f"{v:+.2f}%" if pd.notna(v) else "-")
    st.dataframe(formatted_ann, use_container_width=True)

    csv_bytes = res["equity_df"].round(2).to_csv().encode("utf-8-sig")
    st.download_button(
        label="⬇️ 导出完整净值明细 (CSV)",
        data=csv_bytes,
        file_name=f"portfolio_backtest_{actual_start}_to_{actual_end}.csv",
        mime="text/csv",
    )

# --- Tab 4: 仓位分布与相关性矩阵 ---
with tab_struct:
    col_pie, col_corr = st.columns([1, 1.3])
    with col_pie:
        st.markdown("##### 目标权重分布")
        fig_pie = go.Figure(
            data=[
                go.Pie(
                    labels=list(valid_port_weights.keys()),
                    values=[round(w * 100, 2) for w in valid_port_weights.values()],
                    hole=0.48,
                    marker_colors=PALETTE[: len(valid_port_weights)],
                    textinfo="label+percent",
                )
            ]
        )
        fig_pie.update_layout(
            height=360,
            margin=dict(l=10, r=10, t=20, b=10),
            showlegend=False,
        )
        st.plotly_chart(fig_pie, use_container_width=True)

    with col_corr:
        st.markdown("##### 成分标的收益率相关性矩阵")
        corr_df = res["corr_df"]
        if not corr_df.empty:
            fig_corr = go.Figure(
                data=go.Heatmap(
                    z=corr_df.values,
                    x=corr_df.columns,
                    y=corr_df.index,
                    zmin=-1,
                    zmax=1,
                    colorscale="RdBu_r",
                    text=np.round(corr_df.values, 2),
                    texttemplate="%{text}",
                    hovertemplate="%{x} vs %{y}: %{z:.2f}<extra></extra>",
                )
            )
            fig_corr.update_layout(
                height=360,
                margin=dict(l=10, r=10, t=20, b=10),
            )
            st.plotly_chart(fig_corr, use_container_width=True)
        else:
            st.info("组合包含 2 个及以上标的时将显示相关性热力图。")

# --- Tab 5: 国家队季度持仓表格 ---
with tab_nt:
    col_nt_hdr, col_nt_btn = st.columns([4.5, 1])
    with col_nt_hdr:
        st.markdown("##### 🏛️ 国家队季度重仓 A 股持仓明细")
    with col_nt_btn:
        if st.button("🔄 刷新最新收盘价", key="refresh_nt_prices", use_container_width=True):
            fetch_latest_ashare_close_prices.clear()
            load_national_team_quarterly_holdings.clear()
            st.rerun()

    with st.spinner("正在加载国家队季度持仓并同步最新 A 股收盘价..."):
        nt_df, nt_period, nt_source = load_national_team_quarterly_holdings()

    with st.expander("📤 可选：导入自定义国家队季报 CSV（自动拉取最新收盘价并重算市值）"):
        st.caption("CSV 需包含列：`国家队名称`、`A股名称`、`代码`、`持仓股数`（单位：股）、`本季度新增持仓股数`（单位：股）。")
        uploaded_nt = st.file_uploader("上传国家队持仓 CSV", type=["csv"], key="nt_csv_upload")
        if uploaded_nt is not None:
            try:
                user_nt = pd.read_csv(uploaded_nt, dtype={"代码": str})
                required_cols = {"国家队名称", "A股名称", "代码", "持仓股数", "本季度新增持仓股数"}
                if required_cols.issubset(set(user_nt.columns)):
                    user_nt["代码"] = user_nt["代码"].astype(str).str.strip().str.zfill(6)
                    u_prices, u_src = fetch_latest_ashare_close_prices(tuple(user_nt["代码"].tolist()))
                    user_nt["持仓股数"] = pd.to_numeric(user_nt["持仓股数"], errors="coerce").fillna(0.0)
                    user_nt["本季度新增持仓股数"] = pd.to_numeric(user_nt["本季度新增持仓股数"], errors="coerce").fillna(0.0)
                    user_nt["最新收盘价(元)"] = user_nt["代码"].map(lambda c: round(u_prices.get(c, 0.0), 2))
                    user_nt["持仓股数(万股)"] = (user_nt["持仓股数"] / 1e4).round(2)
                    user_nt["最新市值(亿元)"] = ((user_nt["持仓股数"] * user_nt["最新收盘价(元)"]) / 1e8).round(2)
                    user_nt["本季度新增持仓股数(万股)"] = (user_nt["本季度新增持仓股数"] / 1e4).round(2)
                    user_nt["本季度新增市值(亿元)"] = ((user_nt["本季度新增持仓股数"] * user_nt["最新收盘价(元)"]) / 1e8).round(2)
                    nt_df = user_nt[
                        [
                            "国家队名称",
                            "A股名称",
                            "代码",
                            "持仓股数(万股)",
                            "最新收盘价(元)",
                            "最新市值(亿元)",
                            "本季度新增持仓股数(万股)",
                            "本季度新增市值(亿元)",
                        ]
                    ]
                    nt_source = f"用户导入 CSV · 行情：{u_src}"
                    st.success(f"已成功载入 {len(nt_df)} 条自定义国家队持仓记录！")
                else:
                    st.error(f"CSV 缺少必要列：{', '.join(required_cols - set(user_nt.columns))}")
            except Exception as exc:
                st.error(f"解析 CSV 失败：{exc}")

    st.caption(
        f"报告期：**{nt_period}** | 数据来源：**{nt_source}** | "
        "公式：`最新市值 = 持仓股数 × 最新收盘价`、`本季度新增市值 = 本季度新增持仓股数 × 最新收盘价`（支持下方排序及点击表头排序）"
    )

    f_col1, f_col2, f_col3, f_col4 = st.columns([1.4, 1.2, 1.6, 1.4])
    with f_col1:
        nt_entities = ["全部国家队"] + sorted(nt_df["国家队名称"].unique().tolist())
        selected_nt = st.selectbox("按国家队筛选", options=nt_entities, index=0, key="nt_entity_filter")
    with f_col2:
        change_filter = st.selectbox(
            "按本季度变动筛选",
            options=["全部持仓", "本季度增持 / 新进 (>0)", "本季度减持 (<0)", "持仓不变 (=0)"],
            index=0,
            key="nt_change_filter",
        )
    with f_col3:
        sort_option = st.selectbox(
            "排序方式（最新市值 / 新增市值）",
            options=[
                "最新市值：从高到低 ↓",
                "最新市值：从低到高 ↑",
                "本季度新增市值：从高到低 ↓",
                "本季度新增市值：从低到高 ↑",
                "持仓股数：从高到低 ↓",
            ],
            index=0,
            key="nt_sort_option",
        )
    with f_col4:
        nt_keyword = st.text_input(
            "搜索 A 股名称 / 代码",
            placeholder="如 沪硅 / 卫星 / 601318",
            key="nt_keyword_search",
        )

    filtered_nt = nt_df.copy()
    if selected_nt != "全部国家队":
        filtered_nt = filtered_nt[filtered_nt["国家队名称"] == selected_nt]
    if change_filter == "本季度增持 / 新进 (>0)":
        filtered_nt = filtered_nt[filtered_nt["本季度新增持仓股数(万股)"] > 0]
    elif change_filter == "本季度减持 (<0)":
        filtered_nt = filtered_nt[filtered_nt["本季度新增持仓股数(万股)"] < 0]
    elif change_filter == "持仓不变 (=0)":
        filtered_nt = filtered_nt[filtered_nt["本季度新增持仓股数(万股)"] == 0]

    if nt_keyword.strip():
        kw = nt_keyword.strip().upper()
        filtered_nt = filtered_nt[
            filtered_nt["A股名称"].astype(str).str.upper().str.contains(kw, na=False)
            | filtered_nt["代码"].astype(str).str.upper().str.contains(kw, na=False)
        ]

    sort_map = {
        "最新市值：从高到低 ↓": ("最新市值(亿元)", False),
        "最新市值：从低到高 ↑": ("最新市值(亿元)", True),
        "本季度新增市值：从高到低 ↓": ("本季度新增市值(亿元)", False),
        "本季度新增市值：从低到高 ↑": ("本季度新增市值(亿元)", True),
        "持仓股数：从高到低 ↓": ("持仓股数(万股)", False),
    }
    sort_col, sort_asc = sort_map[sort_option]
    filtered_nt = filtered_nt.sort_values(by=sort_col, ascending=sort_asc).reset_index(drop=True)

    m_nt1, m_nt2, m_nt3, m_nt4 = st.columns(4)
    total_mv = float(filtered_nt["最新市值(亿元)"].sum()) if not filtered_nt.empty else 0.0
    total_new_mv = float(filtered_nt["本季度新增市值(亿元)"].sum()) if not filtered_nt.empty else 0.0
    inc_cnt = int((filtered_nt["本季度新增持仓股数(万股)"] > 0).sum()) if not filtered_nt.empty else 0
    with m_nt1:
        st.metric("当前展示持仓记录", f"{len(filtered_nt)} 条")
    with m_nt2:
        st.metric("合计最新持仓市值", f"¥{total_mv:,.2f} 亿")
    with m_nt3:
        st.metric("本季度净新增市值", f"{total_new_mv:+,.2f} 亿")
    with m_nt4:
        st.metric("本季度增持/新进笔数", f"{inc_cnt} 笔")

    st.dataframe(
        filtered_nt,
        use_container_width=True,
        hide_index=True,
        height=480,
        column_config={
            "国家队名称": st.column_config.TextColumn("国家队名称", width="medium"),
            "A股名称": st.column_config.TextColumn("A股名称", width="small"),
            "代码": st.column_config.TextColumn("代码", width="small"),
            "持仓股数(万股)": st.column_config.NumberColumn(
                "持仓股数 (万股)",
                format="%,.2f",
            ),
            "最新收盘价(元)": st.column_config.NumberColumn(
                "最新收盘价 (元)",
                format="¥%.2f",
            ),
            "最新市值(亿元)": st.column_config.NumberColumn(
                "最新市值 (亿元)",
                help="计算公式：持仓股数 × 最新收盘价",
                format="%,.2f",
            ),
            "本季度新增持仓股数(万股)": st.column_config.NumberColumn(
                "本季度新增股数 (万股)",
                format="%+,.2f",
            ),
            "本季度新增市值(亿元)": st.column_config.NumberColumn(
                "本季度新增市值 (亿元)",
                help="计算公式：本季度新增持仓股数 × 最新收盘价",
                format="%+,.2f",
            ),
        },
    )

    nt_csv_bytes = filtered_nt.to_csv(index=False).encode("utf-8-sig")
    st.download_button(
        label="⬇️ 导出国家队季度持仓明细 (CSV)",
        data=nt_csv_bytes,
        file_name=f"national_team_holdings_{dt.date.today().strftime('%Y%m%d')}.csv",
        mime="text/csv",
        key="download_nt_csv",
    )

st.caption(
    "免责声明：行情数据来源于 Yahoo Finance 复权收盘价，历史回测业绩不代表未来收益；未计入交易佣金、滑点及跨境股息预扣税。"
)
