"""Import hmi-craft-ai style component specs into a 6353 project.

hmi-craft-ai (https://github.com/agenTThink/hmi-craft-ai) is a design skill that
serialises native controls for McgsPro 3.5.1.  Compatibility testing on 3.3.6.6353
showed:

  * its neutral payloads for label / numeric_input / bit_switch / lamp / button
    paste fine on their own, but mixing its picture payload with other controls
    crashes MCGS and its numeric_output payload is rejected;
  * its gauge / percentage_fill / realtime_trend / alarm_strip / alarm_browser
    payloads are accepted, including when mixed with our own controls.

So this adapter builds the core controls with mcgs-max's own 6353 templates and
borrows only the five extended payloads from the skill's native-structures.json
at runtime (nothing from that project is copied into this repository).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from . import binding, builder, controls, labels, page

# 扩展五类：载荷直接取自 hmi-craft-ai 的中性结构
EXTENDED = {
    "gauge": 0x5032,
    "percentage_fill": 0x5031,
    "realtime_trend": 0x502D,
    "alarm_strip": 0x503D,
    "alarm_browser": 0x503D,
}

CORE = ("label", "numeric_output", "numeric_input", "bit_switch", "lamp", "button")

DEFAULT_STRUCTURES = (
    r"D:\HMI-UI-Design-Skill-main\HMI-UI-Design-Skill-main\hmi-ui-design\assets\editor-kit\native-structures.json",
)

_STRUCTURES_CACHE: dict[str, dict] = {}


def _structures_path(explicit: str | None) -> Path:
    candidates = []
    if explicit:
        candidates.append(explicit)
    env = os.environ.get("HMI_CRAFT_AI_STRUCTURES")
    if env:
        candidates.append(env)
    candidates.extend(DEFAULT_STRUCTURES)
    for c in candidates:
        p = Path(c)
        if p.is_file():
            return p
    raise page.PageError(
        "NO_HMI_STRUCTURES",
        "扩展类型（gauge/percentage_fill/realtime_trend/alarm_strip/alarm_browser）"
        "需要 hmi-craft-ai 的 native-structures.json。请安装该技能，或用参数 "
        "native_structures 指定路径，或设置环境变量 HMI_CRAFT_AI_STRUCTURES。",
    )


def _extended_payload(kind: str, explicit: str | None) -> bytes:
    path = _structures_path(explicit)
    key = str(path)
    if key not in _STRUCTURES_CACHE:
        _STRUCTURES_CACHE[key] = json.loads(path.read_text(encoding="utf-8"))
    data = _STRUCTURES_CACHE[key]
    item = (data.get("controls") or {}).get(kind)
    if not item or "payload_hex" not in item:
        raise page.PageError("UNSUPPORTED_CONTROL",
                             f"native-structures.json 里没有 {kind} 的载荷。")
    return bytes.fromhex(item["payload_hex"])


def _rect(comp: dict) -> tuple[int, int, int, int]:
    r = comp.get("rect")
    if not isinstance(r, (list, tuple)) or len(r) != 4:
        raise page.PageError("BAD_RECT", "rect 必须是 [left, top, right, bottom]。")
    try:
        l, t, rr, b = (int(v) for v in r)
    except (TypeError, ValueError):
        raise page.PageError("BAD_RECT", "rect 的四个值必须是整数。") from None
    if l >= rr or t >= b:
        raise page.PageError("BAD_RECT", f"矩形不合法: {r}")
    return (l, t, rr, b)


def hmi_import(window: str, components: list[dict], *,
               replace: bool = False,
               native_structures: str | None = None,
               project: str | None = None) -> dict:
    """Append hmi-craft-ai style components to `window` and save once.

    Each component is a dict with `kind` and `rect` plus optional properties.
    Core kinds are rebuilt with 6353 templates; the five extended kinds use the
    skill's neutral payloads.  `replace=True` clears the existing page first.
    """
    if not isinstance(components, list) or not components:
        raise page.PageError("BAD_ARGUMENT", "components 必须是非空数组。")

    path, records = labels._load(window, project)
    prefixes, valid = labels._binding_context(path)

    if replace:
        payloads, type_ids = [], []
    else:
        payloads, type_ids = labels._payloads(records)

    warnings: list[str] = []
    pending_format: dict[int, dict] = {}

    def bind(payload: bytes, variable: str | None, type_id: int) -> bytes:
        if not variable:
            return payload
        if not prefixes:
            raise page.PageError("NO_DEVICE", "工程里没有配置 PLC 设备，无法绑定变量。")
        if variable not in valid:
            raise page.PageError(
                "UNKNOWN_VARIABLE",
                f"设备通道表里没有 {variable!r}。可用通道见 mcgs_get_device。",
                available=sorted(valid)[:40])
        return binding.write_binding(payload, prefixes, variable, type_id)

    for i, comp in enumerate(components):
        if not isinstance(comp, dict):
            raise page.PageError("BAD_ARGUMENT", f"components[{i}] 必须是对象。")
        kind = comp.get("kind")
        rect = _rect(comp)
        name = comp.get("name") or f"{kind}{len(payloads) + 1}"
        variable = comp.get("variable")

        if kind == "label":
            payload = builder.make_label(
                name, comp.get("caption", ""), rect,
                size_px=comp.get("font_size"), face=comp.get("font_face"),
                weight=comp.get("font_weight"), text_color=comp.get("text_color"),
                fill=comp.get("fill"))
            type_id = 0x5008

        elif kind == "numeric_output":
            payload = builder.make_output(
                name, rect, variable or "0",
                decimals=int(comp.get("decimals") or 0),
                size_px=comp.get("font_size"), face=comp.get("font_face"),
                weight=comp.get("font_weight"), text_color=comp.get("text_color"),
                fill=comp.get("fill"))
            type_id = 0x5008

        elif kind == "numeric_input":
            payload, type_id = builder.make_control(
                kind, name, rect, fill=comp.get("fill"),
                border_color=comp.get("border_color"),
                border_width=comp.get("border_width"))
            # 首次绑定变量时 MCGS 会在保存时把数值格式重置为默认值，
            # 同一次写入里设的格式也会被冲掉，所以带 variable 的输入框要二次写入格式。
            payload = bind(payload, variable, type_id)
            fmt = {k: comp[k] for k in ("decimals", "natural_decimals",
                                        "min_integer_digits", "unit", "unit_enabled",
                                        "minimum", "maximum") if k in comp}
            if fmt:
                if variable:
                    pending_format[len(payloads)] = fmt
                else:
                    payload = builder.set_input_format(payload, **fmt)

        elif kind == "bit_switch":
            payload, type_id = builder.make_control(
                kind, name, rect, fill=comp.get("fill"),
                border_color=comp.get("border_color"),
                border_width=comp.get("border_width"),
                text_off=comp.get("text_off"), text_on=comp.get("text_on"),
                text_font=comp.get("text_font") or comp.get("font_face"))
            payload = bind(payload, variable, type_id)

        elif kind == "lamp":
            payload, type_id = builder.make_control(
                kind, name, rect, fill=comp.get("fill"),
                border_color=comp.get("border_color"),
                border_width=comp.get("border_width"),
                text_off=comp.get("text_off"), text_on=comp.get("text_on"),
                text_font=comp.get("text_font") or comp.get("font_face"))
            payload = bind(payload, variable, type_id)

        elif kind == "button":
            if variable:
                raise page.PageError(
                    "UNSUPPORTED_CONTROL",
                    "按钮存的是动作脚本，不能用 variable 绑定；请用 caption/action_window。")
            payload, type_id = builder.make_control(
                kind, name, rect, fill=comp.get("fill"),
                border_color=comp.get("border_color"),
                border_width=comp.get("border_width"),
                text_off=comp.get("caption") or comp.get("text_off"),
                action_window=comp.get("action_window"))

        elif kind == "picture":
            hexstr = comp.get("native_payload_hex")
            if not hexstr:
                raise page.PageError(
                    "UNSUPPORTED_CONTROL",
                    "picture 需要提供 6353 兼容的 native_payload_hex；"
                    "hmi-craft-ai 的原始 picture 载荷与其它控件混用时会导致 6353 崩溃。")
            try:
                payload = bytes.fromhex(hexstr)
            except ValueError:
                raise page.PageError("BAD_ARGUMENT", "native_payload_hex 不是合法十六进制。") from None
            type_id = 0x5009

        elif kind in EXTENDED:
            hexstr = comp.get("native_payload_hex")
            payload = bytes.fromhex(hexstr) if hexstr else _extended_payload(kind, native_structures)
            type_id = EXTENDED[kind]
            if variable:
                warnings.append(f"{kind} 暂不支持绑定变量，已忽略 variable。")
            warnings.append(f"{kind} 的 rect 暂不生效，载荷保持自带位置。")

        else:
            raise page.PageError(
                "BAD_ARGUMENT",
                f"不认识的 kind {kind!r}。可用: {sorted(CORE + tuple(EXTENDED) + ('picture',))}")

        warnings.extend(labels._image_warning(type_id, comp.get("fill"),
                                              comp.get("border_color"),
                                              comp.get("border_width")))
        payloads.append(payload)
        type_ids.append(type_id)

    result = page.replace_page(window, payloads, type_ids, project=project)

    if pending_format:
        # 第二次写入：读回刚保存的页面，给首次绑定的输入框补上数值格式
        from . import project as project_mod
        info = project_mod.read_project(path)
        saved = next((w for w in info.windows if w.name == window), None)
        if saved is None:
            raise page.PageError("WINDOW_LOST", f"二次写入时找不到窗口 {window!r}。")
        ps = [r["payload"] for r in saved.controls]
        ts = [r["type_id"] for r in saved.controls]
        for idx, fmt in pending_format.items():
            if idx < len(ps):
                ps[idx] = builder.set_input_format(ps[idx], **fmt)
        result = page.replace_page(window, ps, ts, project=project)
        warnings.append("输入框首次绑定后 MCGS 会重置数值格式，已自动二次写入格式。")

    return labels._summary(result, warnings)
