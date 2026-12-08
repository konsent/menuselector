"""만개의 레시피 데이터를 장보기 플래너(recipes.json) 스키마로 정규화하는 모듈."""

from __future__ import annotations

import re
from pathlib import Path

# 현재 앱(recipes.json)에서 사용하는 15개 고정 메뉴 타입
VALID_RECIPE_TYPES = (
    "구이",
    "국",
    "기타",
    "무침",
    "반찬",
    "밥",
    "볶음",
    "분식",
    "조림",
    "찌개",
    "찜",
    "커리",
    "탕",
    "튀김",
    "회",
)

# 단위 표준화 매핑 (원문 표기 -> 앱 표준 단위)
UNIT_ALIASES: dict[str, str] = {
    "T": "큰술",
    "t": "작은술",
    "Ts": "큰술",
    "ts": "작은술",
    "스푼": "큰술",
    "밥숟가락": "큰술",
    "숟가락": "큰술",
    "수저": "큰술",
    "밥수저": "큰술",
    "큰수저": "큰술",
    "작은수저": "작은술",
    "티스푼": "작은술",
    "종이컵": "컵",
    "머그컵": "컵",
    "cup": "컵",
    "G": "g",
    "그램": "g",
    "그람": "g",
    "KG": "kg",
    "Kg": "kg",
    "킬로": "kg",
    "킬로그램": "kg",
    "ML": "ml",
    "Ml": "ml",
    "mL": "ml",
    "cc": "ml",
    "CC": "ml",
    "리터": "L",
    "l": "L",
    "봉": "봉지",
    "쪽": "알",
    "톨": "알",
    "마디": "대",
    "줄기": "대",
    "뿌리": "대",
    "조각": "개",
    "줌": "줌",
    "꼬집": "꼬집",
}

# 수량 없이 단위(표현)만 들어가는 비정형 계량 표현
QUALITATIVE_UNITS = {
    "약간",
    "조금",
    "적당량",
    "적당히",
    "취향껏",
    "기호에 맞게",
    "기호껏",
    "톡톡",
    "솔솔",
    "살짝",
    "넉넉히",
    "충분히",
    "소량",
    "적량",
    "선택",
}

# 흔한 재료명 별칭 -> categories.js 표준명
INGREDIENT_ALIASES: dict[str, str] = {
    "다진마늘": "다진 마늘",
    "간마늘": "다진 마늘",
    "다진대파": "다진 대파",
    "다진 파": "다진 대파",
    "다진파": "다진 대파",
    "다진생강": "다진 생강",
    "다진쪽파": "다진 쪽파",
    "다진부추": "다진 부추",
    "다진김치": "다진 김치",
    "숙주나물": "숙주",
    "멸치다시마육수": "멸치 다시팩",
    "통깨": "참깨",
    "볶은참깨": "참깨",
    "볶은깨": "참깨",
    "후춧가루": "후추",
    "후추가루": "후추",
    "검은후추": "후추",
    "백후추": "후추",
    "달걀": "계란",
    "유정란": "계란",
    "청양고추": "청양고추",
    "풋고추": "고추",
    "고추가루": "고춧가루",
    "고운고춧가루": "고춧가루",
    "굵은고춧가루": "고춧가루",
    "소금": "소금",
    "천일염": "굵은 소금",
    "굵은소금": "굵은 소금",
    "꽃소금": "꽃소금",
    "백설탕": "설탕",
    "황설탕": "설탕",
    "갈색설탕": "설탕",
    "식용유": "식용유",
    "카놀라유": "식용유",
    "포도씨유": "식용유",
    "해바라기유": "식용유",
    "콩기름": "식용유",
    "올리브오일": "올리브유",
    "엑스트라버진올리브유": "올리브유",
    "미림": "맛술",
    "미향": "맛술",
    "요리술": "맛술",
    "정종": "청주",
    "진간장": "진간장",
    "양조간장": "양조간장",
    "국간장": "국간장",
    "조선간장": "국간장",
    "집간장": "국간장",
    "매실청": "매실액",
    "매실엑기스": "매실액",
    "멸치액젓": "멸치액젓",
    "까나리액젓": "까나리액젓",
    "참치액젓": "참치액",
    "감자전분": "감자전분",
    "옥수수전분": "전분가루",
    "전분": "전분가루",
    "파마산치즈": "파마산 치즈",
    "모짜렐라치즈": "모짜렐라 치즈",
    "피자치즈": "모짜렐라 치즈",
    "슬라이스치즈": "슬라이스 치즈",
    "양송이버섯": "양송이버섯",
    "새송이버섯": "새송이버섯",
    "느타리버섯": "느타리버섯",
    "팽이버섯": "팽이버섯",
    "표고버섯": "표고버섯",
    "돼지고기앞다리살": "돼지고기 앞다리살",
    "돼지고기목살": "돼지고기 목살",
    "돼지고기삼겹살": "삼겹살",
    "돼지고기다짐육": "돼지고기 다짐육",
    "소고기다짐육": "소고기 다짐육",
    "소고기국거리": "소고기 국거리용",
    "소고기불고기용": "소고기 불고기용",
    "냉동새우": "냉동 새우",
    "칵테일새우": "새우",
    "스파게티면": "파스타면",
    "파스타": "파스타면",
    "토마토소스": "토마토 스파게티 소스",
    "돈가스소스": "돈까스 소스",
    "데리야끼소스": "데리야끼 소스",
    "스리라차소스": "스리라차 소스",
    "우스터소스": "우스터 소스",
    "다진소고기": "다진 소고기",
}

# 장보기 목록에서 제외할 비구매 항목
EXCLUDED_INGREDIENTS = {
    "물",
    "생수",
    "정수",
    "찬물",
    "뜨거운 물",
    "뜨거운물",
    "따뜻한 물",
    "따뜻한물",
    "미지근한 물",
    "얼음",
}

# 양념/기본재료 그룹 헤더 키워드
SEASONING_GROUP_KEYWORDS = (
    "양념",
    "소스",
    "드레싱",
    "밑간",
    "양념장",
    "육수",
    "조미",
    "시즈닝",
    "기본",
    "고명",
    "마무리",
)


class CategoryCatalog:
    """categories.js에서 재료 분류 및 표준명을 로드해 정규화에 활용."""

    def __init__(self, categories_js_path: Path) -> None:
        self.exact_map: dict[str, str] = {}
        self.no_space_to_canonical: dict[str, str] = {}
        self.seasoning_names: set[str] = set()
        if categories_js_path.exists():
            self._load_from_js(categories_js_path)

    def _load_from_js(self, path: Path) -> None:
        text = path.read_text(encoding="utf-8")
        block_match = re.search(
            r"const\s+ingredientExactCategoryMap\s*=\s*\{(.*?)\n\};",
            text,
            re.S,
        )
        if not block_match:
            return
        block = block_match.group(1)
        for name, category in re.findall(r"'([^']+)'\s*:\s*'([^']+)'", block):
            self.exact_map[name] = category
            self.no_space_to_canonical[name.replace(" ", "")] = name
            if category in ("소스/조미료", "유지류"):
                self.seasoning_names.add(name)

    def normalize_ingredient_name(self, raw_name: str) -> str:
        """원본 재료명에서 불필요한 괄호·기호를 제거하고 표준명으로 매핑."""
        name = raw_name.strip()
        # 괄호 안 부가 설명 제거 (예: "돼지고기 앞다리살 (불고기용)" -> 필요 시 앞부분 사용)
        # 단, 이미 exact_map에 있는 이름이면 그대로 유지
        if name in self.exact_map:
            return name

        # 대괄호/특수문자 제거
        name = re.sub(r"\[[^\]]*\]", "", name)
        # 괄호 안 부가설명 제거 (예: "설탕(또는 매실액)" -> "설탕")
        cleaned = re.sub(r"\([^)]*\)", "", name).strip()
        cleaned = re.sub(r"\s+", " ", cleaned)
        # 끝부분의 특수 기호 제거
        cleaned = cleaned.strip("·•-*~:,/ ")

        if not cleaned:
            cleaned = name.strip()

        no_space = cleaned.replace(" ", "")
        if cleaned in INGREDIENT_ALIASES:
            return INGREDIENT_ALIASES[cleaned]
        if no_space in INGREDIENT_ALIASES:
            return INGREDIENT_ALIASES[no_space]
        if cleaned in self.exact_map:
            return cleaned
        if no_space in self.no_space_to_canonical:
            return self.no_space_to_canonical[no_space]
        return cleaned

    def is_seasoning(self, canonical_name: str, group_title: str = "") -> bool:
        """주재료(ingredients1) vs 양념/기본재료(ingredients2) 판별."""
        if canonical_name in self.seasoning_names:
            return True
        if group_title and any(kw in group_title for kw in SEASONING_GROUP_KEYWORDS):
            # 그룹이 [양념]이더라도 고기/채소 등 명백한 주재료면 ingredients1 유지
            cat = self.exact_map.get(canonical_name)
            if cat in ("육류/가공육", "해산물", "유제품/계란", "곡물/면/떡/가루"):
                return False
            return True
        # 폴백 키워드
        if any(
            kw in canonical_name
            for kw in ("간장", "설탕", "소금", "후추", "고추장", "고춧가루", "된장", "기름", "오일", "식초", "맛술", "액젓", "소스", "물엿", "올리고당", "다시다", "참깨", "깨소금")
        ):
            return True
        return False

    def is_known(self, canonical_name: str) -> bool:
        return canonical_name in self.exact_map


def parse_amount(raw_amount: str, is_seasoning: bool = False) -> tuple[str, str]:
    """만개의 레시피 수량 문자열(예: '600g', '1/2개', '2~3큰술', '약간')을 (quantity, unit)으로 분리."""
    if not raw_amount:
        return "", "적당량"

    text = raw_amount.strip()
    # 괄호 안 부가 설명 제거: "2큰술 (또는 매실액)" -> "2큰술"
    text = re.sub(r"\([^)]*\)", "", text).strip()
    # 물결표 변형 통일
    text = text.replace("∼", "~").replace("-", "~")
    # 분수 유니코드 변환
    text = (
        text.replace("½", "1/2")
        .replace("⅓", "1/3")
        .replace("⅔", "2/3")
        .replace("¼", "1/4")
        .replace("¾", "3/4")
    )

    if not text:
        return "", "적당량"

    # 정성적 표현 체크 ("약간", "적당량", "조금" 등)
    compact = text.replace(" ", "")
    if compact in QUALITATIVE_UNITS or any(
        compact == q for q in QUALITATIVE_UNITS
    ):
        return "", "적당량"

    # "약간", "조금"이 숫자 없이 포함된 경우
    if not re.search(r"\d", text):
        if any(q in text for q in QUALITATIVE_UNITS):
            return "", "적당량"
        if text in UNIT_ALIASES:
            return "", UNIT_ALIASES[text]
        return "", text

    # "약 200g", "대략 1큰술" 등 접두어 제거
    text = re.sub(r"^(약|대략|대충)\s*", "", text)

    # 숫자(정수/소수/분수/범위) + 단위 분리
    # 예: "1/2개", "1.5 큰술", "2~3큰술", "1/2~1컵", "600g"
    match = re.match(
        r"^(\d+(?:\.\d+)?(?:/\d+)?(?:\s*~\s*\d+(?:\.\d+)?(?:/\d+)?)?)\s*(.*)$",
        text,
    )
    if not match:
        return "", text

    qty = re.sub(r"\s+", "", match.group(1))
    unit_raw = match.group(2).strip()

    # 단위 뒤에 붙은 잡다한 수식어 제거 (예: "큰술 정도" -> "큰술", "개 반" 처리)
    unit_raw = re.sub(r"\s*(정도|가량|이상|이하|약간|조금)$", "", unit_raw).strip()

    # "1개 반" -> quantity="1.5", unit="개"
    half_match = re.match(r"^([가-힣a-zA-Z]+)\s*반$", unit_raw)
    if half_match and "/" not in qty and "~" not in qty:
        try:
            qty_val = float(qty) + 0.5
            qty = str(int(qty_val)) if qty_val.is_integer() else str(qty_val)
            unit_raw = half_match.group(1)
        except ValueError:
            pass

    if not unit_raw:
        return qty, ("큰술" if is_seasoning else "개")

    # 첫 토큰 기준 별칭 정규화
    unit = UNIT_ALIASES.get(unit_raw, unit_raw)
    return qty, unit


def clean_menu_title(raw_title: str) -> str:
    """블로그형 긴 레시피 제목을 앱 표시용 간결한 메뉴명으로 정제."""
    title = raw_title.strip()
    # 이모지 및 장식 기호 제거
    title = re.sub(r"[♥♡★☆✨🔥👍💯🍽️🍳🥘🍲🥗~!?]+", " ", title)
    # 대괄호/소괄호/꺽쇠 태그 제거: [신혼밥상], (초간단), <백종원>
    title = re.sub(r"\[[^\]]*\]", " ", title)
    title = re.sub(r"\([^)]*\)", " ", title)
    title = re.sub(r"<[^>]*>", " ", title)
    title = re.sub(r"【[^】]*】", " ", title)
    # 따옴표 제거
    title = title.replace('"', "").replace("'", "").replace("‘", "").replace("’", "")

    # 구분자(-, /, |, :) 뒤의 부가 설명 제거 (앞부분이 2글자 이상일 때)
    for sep in (" - ", " / ", " | ", " : ", " :: ", ", "):
        if sep in title:
            left = title.split(sep, 1)[0].strip()
            if len(left) >= 2:
                title = left

    # 흔한 수식어/마케팅 문구 제거 (긴 형태를 먼저 매칭)
    noise_patterns = [
        r"(절대\s*)?실패\s*없는",
        r"황금\s*레시피",
        r"초간단",
        r"초스피드",
        r"간단하게|간단하고|간단히|간단한|간단",
        r"간편하게|간편하고|간편히|간편한|간편",
        r"쉽고\s*맛있는|맛있게|맛있는|맛난",
        r"아삭아삭한?|향긋한|고소한|상큼한|달콤한|새콤달콤한?|매콤달콤한?|쫀득쫀득한?|몽글몽글한?|보글보글",
        r"존맛탱?",
        r"밥도둑",
        r"뚝딱",
        r"\d+분\s*(완성|컷|반찬|요리)?",
        r"레시피",
        r"만들기",
        r"만드는\s*법",
        r"끓이는\s*법",
        r"볶는\s*법",
        r"무치는\s*법",
        r"조리는\s*법",
        r"굽는\s*법",
        r"꿀팁",
        r"비법",
        r"추천",
        r"완성",
    ]
    for pat in noise_patterns:
        title = re.sub(pat, " ", title)

    title = re.sub(r"\s+", " ", title).strip(" -/|,.:;")

    # 너무 길면(24자 초과) 마지막 핵심 요리명 구절 위주로 축약
    if len(title) > 24:
        words = title.split()
        if len(words) >= 2:
            # 보통 한국어 요리명은 문장 끝쪽에 위치 ("매콤하게 구워 더 맛있는 새송이버섯 매콤구이")
            title = " ".join(words[-2:])
            if len(title) > 24:
                title = title[:24].strip()

    return title or raw_title.strip()[:24]


def infer_recipe_type(menu_name: str, raw_title: str, default_type: str) -> str:
    """요리명과 수집 카테고리를 조합해 15개 앱 표준 type으로 매핑."""
    combined = f"{menu_name} {raw_title}"

    # 명확한 키워드 우선 매핑
    keyword_rules: list[tuple[tuple[str, ...], str]] = [
        (("커리", "카레"), "커리"),
        (("찌개", "짜글이"), "찌개"),
        (("탕", "전골", "수제비", "곰탕", "설렁탕", "갈비탕", "닭볶음탕", "닭도리탕", "매운탕", "해물탕", "샤브샤브"), "탕"),
        (("국", "미역국", "콩나물국", "된장국", "소고기무국", "계란국", "황태국", "육개장"), "국"),
        (("떡볶이", "김밥", "라면", "쫄면", "비빔국수", "잔치국수", "칼국수", "우동", "만두", "순대", "오뎅", "어묵탕", "토스트", "핫도그"), "분식"),
        (("볶음밥", "덮밥", "비빔밥", "주먹밥", "유부초밥", "오므라이스", "리조또", "죽", "솥밥", "영양밥", "김치밥"), "밥"),
        (("무침", "생채", "겉절이", "나물", "샐러드", "초무침", "냉채"), "무침"),
        (("조림", "장조림", "갈비찜" if False else "간장조림", "고추장조림", "강정"), "조림"),
        (("찜", "수육", "보쌈", "백숙", "삼계탕"), "찜"),
        (("튀김", "돈까스", "돈가스", "치킨", "가라아게", "탕수육", "깐풍기", "멘보샤", "고로케"), "튀김"),
        (("구이", "스테이크", "삼겹살", "갈비", "불고기", "함박", "전", "부침개", "계란말이", "오믈렛"), "구이"),
        (("볶음", "잡채", "제육", "두루치기", "파스타", "스파게티"), "볶음"),
        (("회", "육회", "물회", "사시미", "초밥"), "회"),
        (("장아찌", "김치", "깍두기", "피클", "멸치", "진미채", "어묵볶음", "밑반찬"), "반찬"),
    ]

    # 먼저 정제된 메뉴명에서 매칭 시도
    for keywords, recipe_type in keyword_rules:
        if any(kw in menu_name for kw in keywords):
            return recipe_type

    # 기본 카테고리가 유효하면 사용
    if default_type in VALID_RECIPE_TYPES:
        return default_type

    # 원문 제목에서 폴백 매칭
    for keywords, recipe_type in keyword_rules:
        if any(kw in combined for kw in keywords):
            return recipe_type

    return "기타"


def parse_views(views_text: str) -> int:
    """'조회수 1.1만', '조회수 6,353', '173,846' 등을 정수로 변환."""
    if not views_text:
        return 0
    cleaned = views_text.replace("조회수", "").replace(",", "").strip()
    m = re.search(r"(\d+(?:\.\d+)?)\s*만", cleaned)
    if m:
        return int(float(m.group(1)) * 10000)
    m = re.search(r"(\d+(?:\.\d+)?)\s*천", cleaned)
    if m:
        return int(float(m.group(1)) * 1000)
    m = re.search(r"\d+", cleaned)
    return int(m.group(0)) if m else 0
