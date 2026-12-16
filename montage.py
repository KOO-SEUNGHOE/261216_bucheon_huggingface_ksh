"""몽타주 단계별 공개 — 정답 그림 한 장을 질문 수에 따라 '확대 · 모자이크 · 흐림' 정도를 줄여 가며 보여 준다."""

import random

from PIL import Image, ImageFilter

CLEAR_AT = 16        # 이 질문 수에 도달하면 완전히 선명해짐 (남은 4번은 정답 맞히기용)
MAX_ZOOM = 4.0       # 처음에는 4배 확대 → 그림의 일부분만 보임
MAX_PIXEL = 40       # 처음 모자이크 칸 크기(px)
MAX_BLUR = 6.0       # 처음 흐림 정도


def new_focus():
    """처음 확대해서 보여 줄 지점 (가장자리보다 그림 중심 근처가 나오도록 0.3~0.7)."""
    return (random.uniform(0.3, 0.7), random.uniform(0.3, 0.7))


def clarity(used):
    """질문 수 → 선명도 0.0 (거의 안 보임) ~ 1.0 (완전 공개)."""
    return min(1.0, used / CLEAR_AT)


def reveal_view(image, used, focus):
    """정답 그림을 선명도에 맞춰 확대 · 모자이크 · 흐림 처리한 이미지를 돌려준다."""
    c = clarity(used)
    hidden = 1.0 - c
    w, h = image.size

    # 1. 확대: 선명도가 낮을수록 focus 주변만 잘라서 크게 보여 줌
    zoom = 1.0 + (MAX_ZOOM - 1.0) * hidden
    cw, ch = w / zoom, h / zoom
    left = min(max(focus[0] * w - cw / 2, 0), w - cw)
    top = min(max(focus[1] * h - ch / 2, 0), h - ch)
    view = image.crop((int(left), int(top), int(left + cw), int(top + ch))).resize((w, h), Image.LANCZOS)

    # 2. 흐림
    blur = MAX_BLUR * hidden
    if blur > 0.3:
        view = view.filter(ImageFilter.GaussianBlur(blur))

    # 3. 모자이크: 작게 줄였다가 다시 키워서 네모 칸으로 만듦
    pixel = int(MAX_PIXEL * hidden ** 1.5)
    if pixel > 1:
        small = view.resize((max(1, w // pixel), max(1, h // pixel)), Image.NEAREST)
        view = small.resize((w, h), Image.NEAREST)
    return view
