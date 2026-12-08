#!/usr/bin/env python3
"""만개의 레시피 인기 레시피 수집 및 장보기 플래너(recipes.json) 병합 파이프라인.

특징:
- 외부 패키지 없이 Python 3.12+ 표준 라이브러리만으로 동작
- 기존 recipes.json의 링크/메뉴명과 중복되는 레시피는 사전 스킵
- 조회수 필터(--min-views), 요청 간격(--delay), 중간 체크포인트(--resume) 지원
- 기본적으로 staging 파일(data/staged_recipes.json)에 저장하여 검수 후 --merge 가능

사용 예:
  # 1) 인기 레시피 50건 수집 (최소 조회수 10,000 이상, 검수용 파일에 저장)
  python3 scripts/crawl_recipes.py --limit 50 --min-views 10000

  # 2) 특정 카테고리만 테스트 수집 (예: 찌개, 볶음 각 1페이지, 10건 제한)
  python3 scripts/crawl_recipes.py --categories 찌개,볶음 --pages 1 --limit 10 --min-views 5000

  # 3) 수집 완료된 검수 파일을 기존 recipes.json에 백업 후 병합
  python3 scripts/crawl_recipes.py --merge-only data/staged_recipes.json
"""

from __future__ import annotations

import argparse
import html as html_lib
import json
import re
import shutil
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

from recipe_normalizer import (
    EXCLUDED_INGREDIENTS,
    CategoryCatalog,
    clean_menu_title,
    infer_recipe_type,
    parse_amount,
    parse_views,
)

BASE_URL = "https://www.10000recipe.com"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

# 앱 표준 type과 매핑되는 만개의 레시피 주요 카테고리 목록
# (query_params, default_app_type)
CATEGORY_TARGETS: dict[str, tuple[str, str]] = {
    "메인반찬": ("cat4=56", "반찬"),
    "밑반찬": ("cat4=63", "반찬"),
    "국/탕": ("cat4=54", "국"),
    "찌개": ("cat4=55", "찌개"),
    "밥/죽/떡": ("cat4=52", "밥"),
    "면/만두": ("cat4=53", "분식"),
    "볶음": ("cat1=6", "볶음"),
    "조림": ("cat1=36", "조림"),
    "무침": ("cat1=41", "무침"),
    "찜": ("cat1=8", "찜"),
    "구이": ("cat1=67", "구이"),
    "튀김": ("cat1=9", "튀김"),
}


@dataclass
class ListItem:
    recipe_id: str
    url: str
    title: str
    views: int
    default_type: str


class MaterialAreaParser(HTMLParser):
    """#divConfirmedMaterialArea 내부의 [그룹명], 재료명, 수량을 정확히 파싱."""

    def __init__(self) -> None:
        super().__init__()
        self.in_area = False
        self.area_depth = 0
        self.current_group = ""
        self.in_group_title = False
        self.in_li = False
        self.in_name = False
        self.in_ea = False
        self.cur_name_parts: list[str] = []
        self.cur_ea_parts: list[str] = []
        self.cur_group_parts: list[str] = []
        self.items: list[tuple[str, str, str]] = []  # (group, name, amount)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        cls = attr_map.get("class") or ""
        elem_id = attr_map.get("id") or ""

        if not self.in_area:
            if tag == "div" and elem_id == "divConfirmedMaterialArea":
                self.in_area = True
                self.area_depth = 1
            return

        if tag == "div":
            self.area_depth += 1

        if tag == "b" and "ready_ingre3_tt" in cls:
            self.in_group_title = True
            self.cur_group_parts = []
        elif tag == "li":
            self.in_li = True
            self.cur_name_parts = []
            self.cur_ea_parts = []
        elif self.in_li and tag == "div" and "ingre_list_name" in cls:
            self.in_name = True
        elif self.in_li and tag == "span" and "ingre_list_ea" in cls:
            self.in_ea = True

    def handle_endtag(self, tag: str) -> None:
        if not self.in_area:
            return

        if tag == "b" and self.in_group_title:
            self.in_group_title = False
            self.current_group = "".join(self.cur_group_parts).strip()
        elif tag == "div" and self.in_name:
            self.in_name = False
        elif tag == "span" and self.in_ea:
            self.in_ea = False
        elif tag == "li" and self.in_li:
            self.in_li = False
            name = re.sub(r"\s+", " ", "".join(self.cur_name_parts)).strip()
            ea = re.sub(r"\s+", " ", "".join(self.cur_ea_parts)).strip()
            if name:
                self.items.append((self.current_group, name, ea))

        if tag == "div":
            self.area_depth -= 1
            if self.area_depth <= 0:
                self.in_area = False

    def handle_data(self, data: str) -> None:
        if not self.in_area:
            return
        if self.in_group_title:
            self.cur_group_parts.append(data)
        elif self.in_name:
            self.cur_name_parts.append(data)
        elif self.in_ea:
            self.cur_ea_parts.append(data)


def fetch_html(url: str, timeout: int = 12, retries: int = 2) -> str:
    """재시도(백오프)를 지원하는 HTTP GET."""
    last_err: Exception | None = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": USER_AGENT,
                    "Accept-Language": "ko-KR,ko;q=0.9",
                },
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", errors="ignore")
        except (urllib.error.URLError, TimeoutError) as err:
            last_err = err
            if attempt < retries:
                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"요청 실패 ({url}): {last_err}")


def parse_list_page(page_html: str, default_type: str) -> list[ListItem]:
    """목록 페이지 HTML에서 레시피 카드(ID, 링크, 제목, 조회수)를 추출."""
    items: list[ListItem] = []
    seen_ids: set[str] = set()

    # 각 레시피 카드 블록(<li class="common_sp_list_li"> ... </li>) 분리
    cards = re.findall(
        r'<li[^>]*class="[^"]*common_sp_list_li[^"]*"[^>]*>(.*?)</li>',
        page_html,
        re.S,
    )
    for card in cards:
        id_match = re.search(r'href="/recipe/(\d+)"', card)
        if not id_match:
            continue
        recipe_id = id_match.group(1)
        if recipe_id in seen_ids:
            continue
        seen_ids.add(recipe_id)

        title_match = re.search(
            r'class="[^"]*common_sp_caption_tit[^"]*"[^>]*>(.*?)</div>',
            card,
            re.S,
        )
        raw_title = ""
        if title_match:
            raw_title = html_lib.unescape(
                re.sub(r"<[^>]+>", "", title_match.group(1))
            ).strip()

        views_match = re.search(
            r'class="[^"]*common_sp_caption_buyer[^"]*"[^>]*>(.*?)</span>',
            card,
            re.S,
        )
        views = parse_views(views_match.group(1)) if views_match else 0

        items.append(
            ListItem(
                recipe_id=recipe_id,
                url=f"{BASE_URL}/recipe/{recipe_id}",
                title=raw_title,
                views=views,
                default_type=default_type,
            )
        )
    return items


def parse_detail_page(
    detail_html: str,
    item: ListItem,
    catalog: CategoryCatalog,
) -> tuple[dict | None, list[str]]:
    """상세 페이지 HTML에서 recipes.json 스키마 1건을 생성하고 미등록 재료 목록을 함께 반환."""
    # 제목 추출 (상세 페이지 h3 우선, 없으면 목록 제목 사용)
    h3_match = re.search(
        r'class="[^"]*view2_summary[^"]*"[^>]*>.*?<h3[^>]*>(.*?)</h3>',
        detail_html,
        re.S,
    )
    raw_title = (
        html_lib.unescape(re.sub(r"<[^>]+>", "", h3_match.group(1))).strip()
        if h3_match
        else item.title
    )

    # 재료 파싱 (#divConfirmedMaterialArea)
    parser = MaterialAreaParser()
    parser.feed(detail_html)

    if not parser.items:
        return None, []

    ingredients1: list[dict[str, str]] = []
    ingredients2: list[dict[str, str]] = []
    seen_ing: set[str] = set()
    unknown_ingredients: list[str] = []

    for group_title, raw_name, raw_ea in parser.items:
        name = catalog.normalize_ingredient_name(raw_name)
        if not name or name in seen_ing or name in EXCLUDED_INGREDIENTS:
            continue
        seen_ing.add(name)

        seasoning = catalog.is_seasoning(name, group_title)
        qty, unit = parse_amount(raw_ea, is_seasoning=seasoning)
        entry = {"name": name, "quantity": qty, "unit": unit}

        if seasoning:
            ingredients2.append(entry)
        else:
            ingredients1.append(entry)

        if not catalog.is_known(name):
            unknown_ingredients.append(name)

    # 주재료가 하나도 없으면 장보기 플래너용으로 부적합하므로 스킵
    if not ingredients1:
        return None, []

    menu = clean_menu_title(raw_title)
    recipe_type = infer_recipe_type(menu, raw_title, item.default_type)

    recipe_obj = {
        "menu": menu,
        "type": recipe_type,
        "link": item.url,
        "ingredients1": ingredients1,
        "ingredients2": ingredients2,
        "_meta": {
            "recipe_id": item.recipe_id,
            "raw_title": raw_title,
            "views": item.views,
        },
    }
    return recipe_obj, unknown_ingredients


def strip_meta(recipe: dict) -> dict:
    """recipes.json 병합 시 검수용 _meta 필드를 제거."""
    return {
        "menu": recipe["menu"],
        "type": recipe["type"],
        "link": recipe["link"],
        "ingredients1": recipe["ingredients1"],
        "ingredients2": recipe["ingredients2"],
    }


def extract_recipe_id(link: str) -> str | None:
    m = re.search(r"/recipe/(\d+)", link or "")
    return m.group(1) if m else None


def merge_into_recipes(
    recipes_path: Path,
    staged_records: list[dict],
) -> tuple[int, int]:
    """staged 레코드를 기존 recipes.json에 중복 없이 병합(백업 생성 포함)."""
    existing: list[dict] = json.loads(recipes_path.read_text(encoding="utf-8"))
    existing_ids = {
        rid for r in existing if (rid := extract_recipe_id(r.get("link", "")))
    }
    existing_menus = {r.get("menu", "").strip().lower() for r in existing}

    added = 0
    skipped = 0
    for rec in staged_records:
        rid = extract_recipe_id(rec.get("link", ""))
        menu_key = rec.get("menu", "").strip().lower()
        if (rid and rid in existing_ids) or (menu_key and menu_key in existing_menus):
            skipped += 1
            continue
        existing.append(strip_meta(rec))
        if rid:
            existing_ids.add(rid)
        if menu_key:
            existing_menus.add(menu_key)
        added += 1

    if added > 0:
        backup_path = recipes_path.with_suffix(".json.bak")
        shutil.copy2(recipes_path, backup_path)
        recipes_path.write_text(
            json.dumps(existing, ensure_ascii=False, indent=4) + "\n",
            encoding="utf-8",
        )
    return added, skipped


def run_crawl(args: argparse.Namespace) -> int:
    root = Path(args.workspace).resolve()
    recipes_path = root / "recipes.json"
    categories_path = root / "categories.js"
    output_path = Path(args.output)
    if not output_path.is_absolute():
        output_path = root / output_path
    output_path.parent.mkdir(parents=True, exist_ok=True)

    catalog = CategoryCatalog(categories_path)
    print(f"[초기화] categories.js 표준 재료 {len(catalog.exact_map)}개 로드 완료")

    # 기존 recipes.json 중복 체크 집합 구성
    existing_ids: set[str] = set()
    existing_menus: set[str] = set()
    if recipes_path.exists():
        existing_data = json.loads(recipes_path.read_text(encoding="utf-8"))
        for r in existing_data:
            if rid := extract_recipe_id(r.get("link", "")):
                existing_ids.add(rid)
            if menu := r.get("menu", "").strip().lower():
                existing_menus.add(menu)
        print(
            f"[기존 데이터] recipes.json {len(existing_data)}건 "
            f"(링크 ID {len(existing_ids)}개 중복 제외 대상)"
        )

    # 이어받기(--resume) 처리
    collected: list[dict] = []
    if args.resume and output_path.exists():
        collected = json.loads(output_path.read_text(encoding="utf-8"))
        for r in collected:
            if rid := extract_recipe_id(r.get("link", "")):
                existing_ids.add(rid)
            if menu := r.get("menu", "").strip().lower():
                existing_menus.add(menu)
        print(f"[이어받기] 기존 staging 파일에서 {len(collected)}건 복원")

    # 대상 카테고리 선택
    if args.categories:
        selected_names = [c.strip() for c in args.categories.split(",") if c.strip()]
        targets = []
        for name in selected_names:
            if name not in CATEGORY_TARGETS:
                print(
                    f"[오류] 알 수 없는 카테고리: '{name}'. "
                    f"선택 가능: {', '.join(CATEGORY_TARGETS.keys())}",
                    file=sys.stderr,
                )
                return 1
            targets.append((name, *CATEGORY_TARGETS[name]))
    else:
        targets = [(name, *val) for name, val in CATEGORY_TARGETS.items()]

    unknown_all: set[str] = set()
    new_count = 0
    skipped_views = 0
    skipped_dup = 0
    failed = 0

    try:
        for cat_name, query_param, default_type in targets:
            if new_count >= args.limit:
                break
            cat_count = 0
            print(f"\n=== 카테고리 [{cat_name}] 수집 시작 (최대 {args.pages}페이지) ===")

            for page in range(1, args.pages + 1):
                if new_count >= args.limit:
                    break
                if args.per_category > 0 and cat_count >= args.per_category:
                    break
                list_url = (
                    f"{BASE_URL}/recipe/list.html?order=reco&{query_param}&page={page}"
                )
                try:
                    list_html = fetch_html(list_url)
                except RuntimeError as err:
                    print(f"  [경고] 목록 요청 실패: {err}")
                    failed += 1
                    continue

                time.sleep(args.delay)
                cards = parse_list_page(list_html, default_type)
                if not cards:
                    print(f"  [정보] {page}페이지에 레시피 없음, 다음 카테고리로 이동")
                    break

                for card in cards:
                    if new_count >= args.limit:
                        break
                    if args.per_category > 0 and cat_count >= args.per_category:
                        break
                    if card.recipe_id in existing_ids:
                        skipped_dup += 1
                        continue
                    if card.views < args.min_views:
                        skipped_views += 1
                        continue

                    try:
                        detail_html = fetch_html(card.url)
                        time.sleep(args.delay)
                        recipe_obj, unknowns = parse_detail_page(
                            detail_html, card, catalog
                        )
                    except Exception as err:
                        print(f"  [경고] 상세 파싱 실패 ({card.url}): {err}")
                        failed += 1
                        continue

                    if not recipe_obj:
                        continue

                    menu_key = recipe_obj["menu"].strip().lower()
                    if menu_key in existing_menus:
                        skipped_dup += 1
                        continue

                    collected.append(recipe_obj)
                    existing_ids.add(card.recipe_id)
                    existing_menus.add(menu_key)
                    unknown_all.update(unknowns)
                    new_count += 1
                    cat_count += 1

                    print(
                        f"  + [{new_count}/{args.limit}] {recipe_obj['menu']} "
                        f"({recipe_obj['type']}, 주재료 {len(recipe_obj['ingredients1'])}, "
                        f"양념 {len(recipe_obj['ingredients2'])}, 조회수 {card.views:,})"
                    )

                    # 10건마다 중간 체크포인트 저장
                    if new_count % 10 == 0:
                        output_path.write_text(
                            json.dumps(collected, ensure_ascii=False, indent=4) + "\n",
                            encoding="utf-8",
                        )
    except KeyboardInterrupt:
        print("\n[중단] 사용자 요청으로 중단되었습니다. 현재까지 수집된 데이터를 저장합니다.")

    # 최종 staging 저장
    output_path.write_text(
        json.dumps(collected, ensure_ascii=False, indent=4) + "\n",
        encoding="utf-8",
    )

    print("\n================ 수집 요약 ================")
    print(f"신규 수집: {new_count}건 (staging 총 {len(collected)}건)")
    print(f"중복 스킵: {skipped_dup}건 / 조회수 미달 스킵: {skipped_views}건 / 실패: {failed}건")
    print(f"저장 경로: {output_path}")
    if unknown_all:
        sample = sorted(unknown_all)[:20]
        print(
            f"categories.js 미등록 재료 ({len(unknown_all)}개): "
            f"{', '.join(sample)}" + (" ..." if len(unknown_all) > 20 else "")
        )

    if args.merge and collected:
        added, skipped = merge_into_recipes(recipes_path, collected)
        print(
            f"\n[병합 완료] recipes.json에 {added}건 추가 (중복 제외 {skipped}건, 백업: recipes.json.bak)"
        )

    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="만개의 레시피 인기 레시피 수집 및 recipes.json 병합 도구"
    )
    parser.add_argument(
        "--workspace",
        default=".",
        help="프로젝트 루트 경로 (기본: 현재 디렉터리)",
    )
    parser.add_argument(
        "--categories",
        default="",
        help=f"수집할 카테고리 쉼표 구분 (미지정 시 전체). 가능 값: {', '.join(CATEGORY_TARGETS.keys())}",
    )
    parser.add_argument(
        "--pages",
        type=int,
        default=2,
        help="카테고리당 탐색할 최대 페이지 수 (기본: 2)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=50,
        help="이번 실행에서 신규 수집할 최대 레시피 수 (기본: 50)",
    )
    parser.add_argument(
        "--per-category",
        type=int,
        default=0,
        help="카테고리당 최대 수집 건수 (0이면 제한 없음, 골고루 수집 시 예: 5)",
    )
    parser.add_argument(
        "--min-views",
        type=int,
        default=10000,
        help="최소 조회수 필터 (기본: 10000)",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=1.2,
        help="HTTP 요청 간 대기 시간(초, 기본: 1.2)",
    )
    parser.add_argument(
        "--output",
        default="data/staged_recipes.json",
        help="검수용 staging 출력 파일 경로 (기본: data/staged_recipes.json)",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="기존 staging 파일에 이어서 수집",
    )
    parser.add_argument(
        "--merge",
        action="store_true",
        help="수집 완료 후 기존 recipes.json에 자동 병합 (recipes.json.bak 백업 생성)",
    )
    parser.add_argument(
        "--merge-only",
        metavar="STAGED_JSON",
        help="수집 없이 지정한 staging JSON 파일만 기존 recipes.json에 병합",
    )
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    if args.merge_only:
        root = Path(args.workspace).resolve()
        staged_path = Path(args.merge_only)
        if not staged_path.is_absolute():
            staged_path = root / staged_path
        if not staged_path.exists():
            print(f"[오류] 파일을 찾을 수 없습니다: {staged_path}", file=sys.stderr)
            return 1
        records = json.loads(staged_path.read_text(encoding="utf-8"))
        added, skipped = merge_into_recipes(root / "recipes.json", records)
        print(
            f"[병합 완료] recipes.json에 {added}건 추가 (중복 제외 {skipped}건, 백업: recipes.json.bak)"
        )
        return 0

    if args.delay < 0.5:
        print("[주의] 서버 부하 방지를 위해 --delay는 최소 0.5초 이상을 권장합니다.")

    return run_crawl(args)


if __name__ == "__main__":
    raise SystemExit(main())
