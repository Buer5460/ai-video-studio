from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import PromptInteraction, PromptTemplate

BUILTIN_TEMPLATES = (
    {
        "id": "builtin_travel_01",
        "category": "文旅宣传",
        "title": "山间古寺晨雾",
        "prompt_text": (
            "主体：山间古寺与缭绕晨雾。动作与变化：镜头缓慢推进，云雾在山谷间流动，"
            "松枝在微风中轻摆，光线随时间从冷蓝转向暖金。场景环境：远山层叠、石阶、"
            "古松与飞檐。镜头运动：航拍建立场景后缓慢推近，结尾停留于寺门。光线氛围："
            "清晨柔光、柔和阴影、空气感强。画面要求：氛围宁静，无文字与水印。"
        ),
        "tags": ["古风", "自然", "文旅"],
    },
    {
        "id": "builtin_product_01",
        "category": "商品带货",
        "title": "商品质感展示",
        "prompt_text": (
            "主体：一件质感商品置于简洁台面。动作与变化：商品缓慢旋转，光泽随角度变化，"
            "镜头捕捉材质细节。场景环境：干净背景、柔和渐变光。镜头运动：缓慢环绕与推近特写。"
            "光线氛围：商业柔光、轻微反射高光。画面要求：主体清晰、色彩真实、无夸张变形。"
        ),
        "tags": ["电商", "质感", "特写"],
    },
    {
        "id": "builtin_story_01",
        "category": "故事剧情",
        "title": "古风人物独白",
        "prompt_text": (
            "主体：一位古装人物立于庭院。动作与变化：人物缓步向前、衣袖随风轻动，"
            "目光望向远处。场景环境：庭院、竹影、石灯。镜头运动：中景跟随后转为近景。"
            "光线氛围：午后斜射日光、柔和阴影。画面要求：人物一致、动作自然、无面部畸变。"
        ),
        "tags": ["古风", "人物", "剧情"],
    },
    {
        "id": "builtin_camera_01",
        "category": "运镜特效",
        "title": "一镜到底穿越",
        "prompt_text": (
            "主体：一条连续穿越的镜头路径。动作与变化：镜头从前景穿过门框进入庭院，"
            "再掠过水面转向远山，全程无跳切。场景环境：古建、庭院、水面、远山。"
            "镜头运动：稳定一镜到底、速度平滑变化。光线氛围：清晨逆光与柔和光晕。"
            "画面要求：空间连续、无闪烁、无突变。"
        ),
        "tags": ["运镜", "一镜到底", "国风"],
    },
    {
        "id": "builtin_guofeng_01",
        "category": "国风/古风",
        "title": "竹林晨光",
        "prompt_text": (
            "主体：竹林与小径。动作与变化：竹叶轻摇、薄雾流动、光斑在地面移动。"
            "场景环境：茂密竹林、石板小径、远处的亭角。镜头运动：低机位缓慢推进。"
            "光线氛围：晨光穿透竹叶形成柔和光斑，色调青绿。画面要求：国风意境、安静自然。"
        ),
        "tags": ["国风", "竹林", "自然"],
    },
)

CATEGORIES = sorted({item["category"] for item in BUILTIN_TEMPLATES} | {"我的词库"})


def seed_builtin_templates(db: Session) -> None:
    existing = set(db.scalars(select(PromptTemplate.id)).all())
    for item in BUILTIN_TEMPLATES:
        if item["id"] in existing:
            continue
        db.add(
            PromptTemplate(
                id=item["id"],
                tenant_id=None,
                category=item["category"],
                title=item["title"],
                prompt_text=item["prompt_text"],
                tags=list(item["tags"]),
                source="builtin",
                created_by="system",
            )
        )
    db.commit()


def list_templates(
    db: Session,
    tenant_id: str,
    category: str | None,
    keyword: str | None,
    scope: str,
) -> list[dict]:
    seed_builtin_templates(db)
    statement = select(PromptTemplate).where(
        (PromptTemplate.tenant_id.is_(None))
        | (PromptTemplate.tenant_id == tenant_id)
    )
    if scope == "mine":
        statement = statement.where(PromptTemplate.tenant_id == tenant_id)
    if category and category != "全部":
        statement = statement.where(PromptTemplate.category == category)
    templates = db.scalars(statement.order_by(PromptTemplate.created_at)).all()
    needle = (keyword or "").strip().lower()
    favorites = set(
        db.scalars(
            select(PromptInteraction.template_id).where(
                PromptInteraction.tenant_id == tenant_id,
                PromptInteraction.action == "favorite",
            )
        ).all()
    )
    result = []
    for template in templates:
        haystack = f"{template.title} {template.category} {' '.join(template.tags or [])}".lower()
        if needle and needle not in haystack:
            continue
        result.append(
            {
                "template_id": template.id,
                "category": template.category,
                "title": template.title,
                "prompt_text": template.prompt_text,
                "tags": template.tags or [],
                "source": template.source,
                "use_count": template.use_count,
                "favorited": template.id in favorites,
            }
        )
    return result


def create_personal_template(
    db: Session,
    tenant_id: str,
    user_id: str,
    title: str,
    prompt_text: str,
    category: str,
    tags: list[str],
) -> dict:
    template = PromptTemplate(
        id=f"tpl_{uuid.uuid4().hex}",
        tenant_id=tenant_id,
        category=category,
        title=title,
        prompt_text=prompt_text,
        tags=tags,
        source="tenant",
        created_by=user_id,
    )
    db.add(template)
    db.commit()
    db.refresh(template)
    return {
        "template_id": template.id,
        "category": template.category,
        "title": template.title,
        "prompt_text": template.prompt_text,
        "tags": template.tags,
        "source": template.source,
        "use_count": template.use_count,
        "favorited": False,
    }


def record_interaction(
    db: Session,
    tenant_id: str,
    user_id: str,
    template_id: str,
    action: str,
    db_session_factory=None,
) -> dict:
    template = db.get(PromptTemplate, template_id)
    if not template or template.tenant_id not in (None, tenant_id):
        raise LookupError("Template not found")
    existing = db.scalar(
        select(PromptInteraction).where(
            PromptInteraction.tenant_id == tenant_id,
            PromptInteraction.user_id == user_id,
            PromptInteraction.template_id == template_id,
            PromptInteraction.action == action,
        )
    )
    created = existing is None
    if created:
        db.add(
            PromptInteraction(
                id=f"pi_{uuid.uuid4().hex}",
                tenant_id=tenant_id,
                user_id=user_id,
                template_id=template_id,
                action=action,
            )
        )
    if action == "use" and created:
        template.use_count += 1
    db.commit()
    return {
        "template_id": template_id,
        "action": action,
        "created": created,
        "use_count": template.use_count,
    }
