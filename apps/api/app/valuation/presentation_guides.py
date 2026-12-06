from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ModelGuide:
    display_name: str
    approach: str
    explanation: str
    input_labels: dict[str, str]
    result_labels: dict[str, str]
    formula_explanation: str = ""
    formula_legend: dict[str, str] = field(default_factory=dict)
    input_explanations: dict[str, str] = field(default_factory=dict)


MODEL_GUIDES: dict[str, ModelGuide] = {
    "pb_roe": ModelGuide(
        display_name="PB-ROE",
        approach=(
            "金融企业的价值主要来自净资产和持续资本回报，"
            "适合用 ROE 与必要回报率估算合理 PB。"
        ),
        explanation=(
            "PB-ROE 关注每单位净资产能创造多少回报。"
            "金融企业依靠留存资本继续创造利润，因此不能只看单期利润。"
            "ROE 越高、投资者要求的回报越低，市场通常愿意给更高 PB；"
            "如果 ROE 低于必要回报率，合理 PB 会被压低。"
        ),
        input_labels={
            "roe": "可持续 ROE",
            "growth": "长期增长",
            "required_return": "必要回报率",
            "book_value_per_share": "每股净资产",
        },
        result_labels={
            "fair_pb": "合理 PB",
            "fair_price": "合理股价",
        },
        formula_explanation=(
            "公式先计算合理 PB：把 ROE 超过长期增长的部分，"
            "除以投资者要求回报率超过长期增长的部分。"
            "再用合理 PB 乘以每股净资产，得到每股合理价值。"
        ),
        formula_legend={
            "ROE": "可持续 ROE",
            "g": "长期增长",
            "r": "必要回报率",
            "PB_{fair}": "合理 PB",
            "BPS": "每股净资产",
        },
        input_explanations={
            "roe": (
                "这里优先使用最近三年年度 ROE 的均值作为正常化 ROE，"
                "避免单一年份的投资波动或会计口径改变扭曲估值；"
                "历史缺失时才退回最近报告期 ROE。"
            ),
            "book_value_per_share": (
                "每股净资产是归母净资产除以总股本，"
                "表示每股对应的账面权益，本次用它把合理 PB 换算成每股合理价值。"
            ),
        },
    ),
    "pev_sensitivity": ModelGuide(
        display_name="P/EV",
        approach=(
            "保险公司的长期价值主要来自内含价值，"
            "适合用 P/EV 估算市场愿意支付的价格。"
        ),
        explanation=(
            "P/EV 衡量市场愿意为一元内含价值支付多少价格，"
            "适合寿险业务占比较高、内含价值披露稳定的公司。"
        ),
        input_labels={
            "ev_per_share": "每股内含价值",
            "pev_low": "保守 P/EV",
            "pev_mid": "中性 P/EV",
            "pev_high": "乐观 P/EV",
        },
        result_labels={
            "fair_price_low": "保守价值",
            "fair_price_mid": "中性价值",
            "fair_price_high": "乐观价值",
        },
        formula_legend={
            "V_i": "第 i 档每股合理价值",
            "EVPS": "每股内含价值",
            "P/EV_i": "第 i 档市价内含价值倍数",
        },
    ),
    "normalized_earnings_pe": ModelGuide(
        display_name="正常化 PE",
        approach=(
            "周期公司的当期利润容易受行业高低点影响，"
            "适合先把盈利拉回常态，再使用合理 PE。"
        ),
        explanation=(
            "正常化 PE 用常态盈利代替周期高点或低点利润，"
            "避免把单一年份的异常盈利直接外推。"
        ),
        input_labels={
            "normalized_eps": "正常化 EPS",
            "fair_pe_low": "保守合理 PE",
            "fair_pe_mid": "中性合理 PE",
            "fair_pe_high": "乐观合理 PE",
        },
        result_labels={
            "fair_price_low": "保守价值",
            "fair_price_mid": "中性价值",
            "fair_price_high": "乐观价值",
        },
        formula_legend={
            "P_i": "第 i 档每股合理价格",
            "EPS_{normalized}": "正常化每股收益",
            "PE_i": "第 i 档合理市盈率",
        },
    ),
    "ev_ebitda": ModelGuide(
        display_name="EV/EBITDA",
        approach=(
            "重资产公司的折旧和资本开支较大，"
            "适合先比较企业整体价值，再扣除净债务。"
        ),
        explanation=(
            "EV/EBITDA 把股权和债务放在一起比较，"
            "适合折旧较大的周期制造企业。"
        ),
        input_labels={
            "ebitda": "EBITDA",
            "debt": "有息负债",
            "cash": "现金",
            "shares": "总股本",
            "multiple_low": "保守 EV/EBITDA",
            "multiple_mid": "中性 EV/EBITDA",
            "multiple_high": "乐观 EV/EBITDA",
        },
        result_labels={
            "fair_price_low": "保守价值",
            "fair_price_mid": "中性价值",
            "fair_price_high": "乐观价值",
        },
        formula_legend={
            "V": "每股合理价值",
            "EBITDA": "息税折旧摊销前利润",
            "m": "EV/EBITDA 倍数",
            "Debt": "有息负债",
            "Cash": "现金及等价物",
            "Shares": "总股本",
        },
    ),
    "gordon_reverse": ModelGuide(
        display_name="Gordon 反推",
        approach=(
            "分红稳定的成熟公司，可以用股息和永续增长估算价值，"
            "并反推当前价格隐含的增长预期。"
        ),
        explanation=(
            "Gordon 模型假设股息按固定速度长期增长，"
            "适合成熟稳定的分红企业。"
        ),
        input_labels={
            "dividend_next": "下一期每股股息",
            "required_return": "必要回报率",
            "growth": "长期增长",
            "current_price": "当前股价",
        },
        result_labels={
            "fair_value": "合理价值",
            "implied_growth": "隐含增长",
        },
        formula_legend={
            "V": "合理价值",
            "D_1": "下一期每股股息",
            "r": "必要回报率",
            "g": "长期增长率",
            "g_{implied}": "当前价格隐含增长率",
            "P": "当前股价",
        },
    ),
    "peg": ModelGuide(
        display_name="PEG",
        approach=(
            "仍有一定成长性的公司，适合把盈利增速和估值倍数放在一起比较。"
        ),
        explanation=(
            "PEG 用来判断盈利增速是否支撑当前估值。"
            "增速假设变化对结果影响很大。"
        ),
        input_labels={
            "eps": "每股收益",
            "growth_pct": "盈利增速",
            "current_price": "当前股价",
            "target_peg": "目标 PEG",
        },
        result_labels={
            "current_peg": "当前 PEG",
            "fair_pe": "合理 PE",
            "fair_price": "合理股价",
        },
        formula_legend={
            "PE_{fair}": "合理市盈率",
            "PEG_{target}": "目标 PEG",
            "g": "盈利增速",
            "V": "合理股价",
            "EPS": "每股收益",
        },
    ),
    "constituent_pb_harmonic": ModelGuide(
        display_name="成分 PB",
        approach=(
            "ETF 的估值取决于成分资产，适合用前十大成分的加权调和 PB 代表组合水平。"
        ),
        explanation=(
            "调和平均可以降低高 PB 成分被普通权重平均稀释的影响。"
        ),
        input_labels={"components": "前十大成分权重与 PB"},
        result_labels={
            "representative_pb": "代表 PB",
            "coverage_pct": "成分覆盖",
        },
        formula_legend={
            "PB_{top10}": "前十大成分代表 PB",
            "C": "前十大成分权重合计",
            "w_i": "第 i 个成分权重",
            "PB_i": "第 i 个成分 PB",
        },
    ),
    "nav_premium_discount": ModelGuide(
        display_name="NAV 折溢价",
        approach="ETF 交易价格可能高于或低于份额净值，需要比较市价与 NAV。",
        explanation="折溢价反映交易价格相对基金净值的偏离。",
        input_labels={"price": "ETF 市价", "nav": "份额净值"},
        result_labels={"premium_discount_pct": "折溢价率"},
        formula_legend={
            "premium": "折溢价率",
            "P": "ETF 市价",
            "NAV": "份额净值",
        },
    ),
    "index_percentile": ModelGuide(
        display_name="指数历史分位",
        approach="ETF 估值更适合与自身历史比较，而不是直接跨指数比较绝对倍数。",
        explanation="历史分位表示当前估值在自身历史样本中的相对位置。",
        input_labels={
            "current_value": "当前估值",
            "history": "历史估值序列",
        },
        result_labels={
            "percentile": "历史分位",
            "history_median": "历史中位数",
        },
        formula_legend={
            "p": "历史分位",
            "x_i": "第 i 个历史样本",
            "x": "当前估值",
            "N": "历史样本数",
        },
    ),
}
