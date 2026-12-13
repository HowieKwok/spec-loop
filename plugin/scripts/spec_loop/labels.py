"""git porcelain 状态码的可读标签。"""

STATUS_LABELS = {
    "A": "新增",
    "M": "修改",
    "D": "删除",
    "R": "重命名",
    "C": "复制",
    "U": "冲突",
    "T": "类型变更",
}


def status_label(status):
    """把 porcelain 状态码转为可读标签；未知码保留原值。"""
    text = str(status or "").strip()
    if not text:
        return "未知"
    if text == "??":
        return "新增"
    if text in ("UU", "AA", "DD", "AU", "UA", "DU", "UD"):
        return "冲突"
    return STATUS_LABELS.get(text[0], text)
