from __future__ import annotations

from dataclasses import asdict, dataclass, field


@dataclass
class Element:
    kind: str                  # heading | para | figure | table
    text: str = ""
    level: int = 0
    image: str = ""            # 相对书籍根目录的路径，如 images/p0001_f1.png
    caption: str = ""
    bbox: tuple = ()           # (x0, y0, x1, y1)，与页高同一坐标系
    page: int = 0
    engine: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        d["bbox"] = list(self.bbox) if self.bbox else []
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Element":
        bbox = tuple(d.get("bbox") or ())
        return cls(
            kind=d["kind"],
            text=d.get("text", ""),
            level=d.get("level", 0),
            image=d.get("image", ""),
            caption=d.get("caption", ""),
            bbox=bbox,
            page=d.get("page", 0),
            engine=d.get("engine", ""),
        )


@dataclass
class PageResult:
    index: int                  # 1-based
    engine: str = "native"
    elements: list = field(default_factory=list)
    confidence: float = 1.0
    page_width: float = 0.0
    page_height: float = 0.0
    notes: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "engine": self.engine,
            "elements": [e.to_dict() for e in self.elements],
            "confidence": self.confidence,
            "page_width": self.page_width,
            "page_height": self.page_height,
            "notes": list(self.notes),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "PageResult":
        return cls(
            index=d["index"],
            engine=d.get("engine", ""),
            elements=[Element.from_dict(e) for e in d.get("elements", [])],
            confidence=d.get("confidence", 1.0),
            page_width=d.get("page_width", 0.0),
            page_height=d.get("page_height", 0.0),
            notes=list(d.get("notes", [])),
        )

    def images_exist(self, book_dir) -> bool:
        from pathlib import Path
        for el in self.elements:
            if el.image and not (Path(book_dir) / el.image).exists():
                return False
        return True
