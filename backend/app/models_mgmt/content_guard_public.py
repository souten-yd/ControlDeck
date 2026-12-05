"""クラウド行きの守り（content_guard）が「公開の文の決まり文句」で誤って止めないための、同梱の公開の言い回し。

守る資料（本・規格）にも、論文誌の名前（参考文献）や頻出の技術用語の定義は出る。同じ言い回しは公開の文にも出るので、
その窓の指紋は持たない（content_guard.build_index が差し引く）。ここに置くのは公開の事実としての名前・用語だけで、
守る資料の本文は一切入れない。外部からは取得しない（コード中の組み合わせで作る）。
2026-12-05 DeepResearch の物差しの採点で 7 問が止まった件（docs/ISSUES.md）。測定は tests/test_content_guard_eval.py。
"""
from __future__ import annotations

import itertools

import numpy as np

_TOPICS = (
    "Power Electronics", "Industrial Electronics", "Electron Devices", "Electromagnetic Compatibility", "Circuits and Systems",
    "Magnetics", "Industry Applications", "Power Delivery", "Power Systems", "Smart Grid", "Energy Conversion", "Sustainable Energy",
    "Components, Packaging and Manufacturing Technology", "Very Large Scale Integration (VLSI) Systems", "Microwave Theory and Techniques",
    "Antennas and Propagation", "Signal Processing", "Information Theory", "Communications", "Computers", "Neural Networks and Learning Systems",
    "Pattern Analysis and Machine Intelligence", "Automatic Control", "Instrumentation and Measurement", "Vehicular Technology",
    "Transportation Electrification", "Semiconductor Manufacturing", "Nuclear Science", "Dielectrics and Electrical Insulation",
    "Applied Superconductivity", "Plasma Science", "Mobile Computing", "Parallel and Distributed Systems", "Software Engineering",
    "Knowledge and Data Engineering", "Image Processing", "Medical Imaging", "Biomedical Engineering", "Robotics", "Cybernetics",
    "Industrial Informatics", "Control Systems Technology", "Sensors", "Reliability", "Device and Materials Reliability",
    "Circuits and Systems for Video Technology", "Wireless Communications", "Cloud Computing", "Big Data", "Evolutionary Computation",
)
_PUBLISHERS = ("IEEE Transactions on", "IEEE Journal of", "IEEE Journal on", "IEEE Letters of the")
_JOURNALS = (
    "Applied Physics Letters", "Journal of Applied Physics", "Physical Review Letters", "Physical Review B", "Nature Communications",
    "Nature Electronics", "Nature Materials", "Science Advances", "Proceedings of the National Academy of Sciences",
    "Journal of Power Sources", "Journal of the Electrochemical Society", "Solid-State Electronics", "Microelectronics Reliability",
    "Journal of Electronic Materials", "Materials Science and Engineering", "Advanced Materials", "Advanced Functional Materials",
    "Energy Conversion and Management", "Applied Energy", "Renewable and Sustainable Energy Reviews",
    "International Journal of Electrical Power and Energy Systems",
    "IEEE Electron Device Letters", "IEEE Power Electronics Magazine", "IEEE Industrial Electronics Magazine", "IEEE Spectrum",
    "IEEE Solid-State Circuits Letters", "IEEE Journal of Solid-State Circuits",
    "IEEE Journal of Emerging and Selected Topics in Power Electronics", "Proceedings of the IEEE", "IEEE Communications Magazine",
    "ACM Computing Surveys", "Communications of the ACM", "Journal of Machine Learning Research", "Neural Information Processing Systems",
    "International Conference on Machine Learning", "Association for Computational Linguistics", "arXiv preprint",
    "Applied Power Electronics Conference and Exposition", "Energy Conversion Congress and Exposition",
    "International Symposium on Power Semiconductor Devices and ICs",
    "European Conference on Power Electronics and Applications", "International Symposium on Electromagnetic Compatibility",
    "Design, Automation and Test in Europe", "International Solid-State Circuits Conference", "Symposium on VLSI Technology and Circuits",
    "International Electron Devices Meeting", "Design Automation Conference", "International Symposium on Computer Architecture",
)
# 頻出の技術用語・定義の言い回し（一般語としての定義の一節。特定の資料の文ではない）
_TERMS = (
    "junction field-effect transistor", "metal-oxide-semiconductor field-effect transistor", "insulated-gate bipolar transistor",
    "high electron mobility transistor", "wide bandgap semiconductor", "silicon carbide power MOSFET",
    "gallium nitride high electron mobility transistor",
    "electromagnetic interference", "electromagnetic compatibility", "common-mode noise and differential-mode noise",
    "line impedance stabilization network",
    "spread spectrum clock generation", "zero voltage switching", "zero current switching", "pulse width modulation", "power factor correction",
    "resonant converter", "series resonant inductor and resonant capacitor", "dc-dc converter", "switching frequency", "total harmonic distortion",
    "safety capacitor connected between line and ground", "Y capacitor is connected between the line and the protective earth",
    "X capacitor is connected across the line",
    "leakage current", "parasitic capacitance", "parasitic inductance", "printed circuit board", "system on chip", "large language model",
    "inference server", "key-value cache", "graphics processing unit", "high bandwidth memory", "through-silicon via", "advanced packaging",
    "chiplet interconnect", "universal chiplet interconnect express", "die-to-die interface", "machine learning", "artificial intelligence",
    "neural network", "the International Organization for Standardization", "the International Electrotechnical Commission",
    "Institute of Electrical and Electronics Engineers",
)


# 言い回しの前後に付く決まった言葉（参考文献の書式）。窓は 16 字なので、言い回しの端をまたぐ窓まで公開の指紋にして、
# 端の窓だけが残って「かたまり」になるのを防ぐ
_BEFORE = ("in ", "in proc. ", "in: ")
_AFTER = (", vol", " vol", ", no", ", pp", ", 20", " 20", ", ", ". ", " (", " and ", " is ", " are ")


def phrases() -> list[str]:
    base = [f"{p} {t}" for p, t in itertools.product(_PUBLISHERS, _TOPICS)] + list(_JOURNALS) + list(_TERMS)
    out = list(base)
    for b in base:
        out += [b + a for a in _AFTER] + [x + b for x in _BEFORE]
    return out


_cache: np.ndarray | None = None


def hashes() -> np.ndarray:
    """同梱の公開の言い回しの全ての窓の hash（ソート済み・重複なし）。"""
    global _cache
    if _cache is None:
        from app.models_mgmt import content_guard

        parts = [content_guard.window_hashes(t) for t in phrases()]
        _cache = np.unique(np.concatenate(parts)) if parts else np.empty(0, dtype=np.uint64)
    return _cache
