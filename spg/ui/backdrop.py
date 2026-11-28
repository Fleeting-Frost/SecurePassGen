"""Background image renderer and wallpaper-backed canvas container."""

from __future__ import annotations

import os
import tkinter as tk

from PIL import Image, ImageFilter, ImageOps, ImageTk

from ..core import paths
from .theme import C, is_dark, pick

# Source image handling.
_MAX_SOURCE_PX = 2560
_MIN_RENDER_EDGE = 1
_CROP_CENTERING = (0.5, 0.28)

# Wallpaper effects.
_MAX_BLUR = 16
_MAX_DIM = 92
_DIM_PERCENT = 100.0
_VEIL_DARK_RGB = (10, 14, 23)
_VEIL_LIGHT_RGB = (241, 245, 249)
_FALLBACK_DARK_RGB = (11, 15, 23)
_FALLBACK_LIGHT_RGB = (241, 245, 249)

# Request guards, caches and scheduling.
_MIN_BG_EDGE = 16
_PIL_CACHE_LIMIT = 8
_PHOTO_CACHE_LIMIT = 12
_RESIZE_DEBOUNCE_MS = 40
_OFFSCREEN_Y = 1000
_EDGE_TOLERANCE = 4
_BLEND_SNAP = 0.001
_PREVIEW_SIZE = (240, 135)


def _veil_rgb(dark: bool) -> tuple[int, int, int]:
    """Return the dimming veil color for the given appearance."""
    return _VEIL_DARK_RGB if dark else _VEIL_LIGHT_RGB


def _fallback_rgb(dark: bool) -> tuple[int, int, int]:
    """Return the solid color used when no wallpaper can be rendered."""
    return _FALLBACK_DARK_RGB if dark else _FALLBACK_LIGHT_RGB


class BackdropManager:
    """Loads, crops, blurs, dims and caches the current background wallpaper."""

    def __init__(self, app):
        self.app = app
        self._src_cache: tuple[str, Image.Image] | None = None
        self._pil_cache: dict[tuple, Image.Image] = {}
        self._photo_cache: dict[tuple, ImageTk.PhotoImage] = {}

    def resolved_path(self) -> str:
        """Return the custom background path when set, otherwise the bundled default."""
        custom = (self.app.settings.bg_path or "").strip()
        if custom and os.path.isfile(custom):
            return custom
        return paths.default_bg_path()

    def _source(self) -> Image.Image | None:
        """Load the wallpaper as RGB, downscaling oversized sources once and caching them."""
        path = self.resolved_path()
        if not path or not os.path.isfile(path):
            return None
        if self._src_cache and self._src_cache[0] == path:
            return self._src_cache[1]
        try:
            with Image.open(path) as im:
                rgb = im.convert("RGB")
                if max(rgb.size) > _MAX_SOURCE_PX:
                    rgb.thumbnail((_MAX_SOURCE_PX, _MAX_SOURCE_PX), Image.LANCZOS)
            self._src_cache = (path, rgb)
            return rgb
        except Exception:
            return None

    def invalidate(self, clear_source: bool = True) -> None:
        """Drop rendered caches, and optionally the decoded source image as well."""
        self._photo_cache.clear()
        self._pil_cache.clear()
        if clear_source:
            self._src_cache = None

    def _crop(self, src: Image.Image, w: int, h: int) -> Image.Image:
        """Cover-fit the source to the requested size with the wallpapers' crop centering."""
        return ImageOps.fit(
            src,
            (max(_MIN_RENDER_EDGE, w), max(_MIN_RENDER_EDGE, h)),
            Image.LANCZOS,
            centering=_CROP_CENTERING,
        )

    def _blur(self, image: Image.Image) -> Image.Image:
        """Apply the configured Gaussian blur radius when it is above zero."""
        blur = max(0, min(_MAX_BLUR, int(self.app.settings.bg_blur)))
        if blur > 0:
            return image.filter(ImageFilter.GaussianBlur(radius=blur))
        return image

    def _dim(self, image: Image.Image, use_dark: bool) -> Image.Image:
        """Blend the configured dimming veil over the image."""
        dim = max(0, min(_MAX_DIM, int(self.app.settings.bg_dim))) / _DIM_PERCENT
        if dim > 0:
            veil = Image.new("RGB", image.size, _veil_rgb(use_dark))
            return Image.blend(image, veil, dim)
        return image

    def _render_pil(self, w: int, h: int, dark: bool | None = None) -> Image.Image | None:
        """Render the wallpaper for the requested size, or None when no source is available."""
        src = self._source()
        if src is None:
            return None
        use_dark = is_dark() if dark is None else bool(dark)
        fitted = self._crop(src, w, h)
        fitted = self._blur(fitted)
        return self._dim(fitted, use_dark)

    def _cache_key(self, w: int, h: int, dark: bool) -> tuple[str, int, int, int, int, bool]:
        """Build the render cache key from the source path, size and effect settings."""
        return (
            self.resolved_path(),
            w,
            h,
            int(self.app.settings.bg_dim),
            int(self.app.settings.bg_blur),
            bool(dark),
        )

    def _bg_size_ok(self, w: int, h: int) -> bool:
        """Return True when backgrounds are enabled and the requested size is renderable."""
        return bool(self.app.settings.bg_enabled) and w >= _MIN_BG_EDGE and h >= _MIN_BG_EDGE

    def _get_pil(self, w: int, h: int, dark: bool) -> Image.Image | None:
        key = self._cache_key(w, h, dark)
        cached = self._pil_cache.get(key)
        if cached is not None:
            return cached
        rendered = self._render_pil(w, h, dark=dark)
        if rendered is None:
            return None
        if len(self._pil_cache) > _PIL_CACHE_LIMIT:
            self._pil_cache.clear()
        self._pil_cache[key] = rendered
        return rendered

    def get_photo(self, w: int, h: int, dark: bool | None = None) -> ImageTk.PhotoImage | None:
        """Return a cached PhotoImage of the wallpaper for the requested size."""
        if not self._bg_size_ok(w, h):
            return None
        use_dark = is_dark() if dark is None else bool(dark)
        key = self._cache_key(w, h, use_dark)
        cached = self._photo_cache.get(key)
        if cached is not None:
            return cached
        rendered = self._get_pil(w, h, use_dark)
        if rendered is None:
            return None
        photo = ImageTk.PhotoImage(rendered)
        if len(self._photo_cache) > _PHOTO_CACHE_LIMIT:
            self._photo_cache.clear()
        self._photo_cache[key] = photo
        return photo

    def get_blended_photo(self, w: int, h: int, dark_t: float) -> ImageTk.PhotoImage | None:
        """Blend between Light (dark_t=0.0) and Dark (dark_t=1.0) wallpapers for smooth theme morph."""
        if not self._bg_size_ok(w, h):
            return None
        if dark_t <= _BLEND_SNAP:
            return self.get_photo(w, h, dark=False)
        if dark_t >= 1.0 - _BLEND_SNAP:
            return self.get_photo(w, h, dark=True)
        light_im = self._get_pil(w, h, False)
        dark_im = self._get_pil(w, h, True)
        if light_im is None or dark_im is None:
            return None
        blended = Image.blend(light_im, dark_im, max(0.0, min(1.0, float(dark_t))))
        return ImageTk.PhotoImage(blended)

    def preview_image(self, size: tuple[int, int] = _PREVIEW_SIZE) -> Image.Image:
        """Render a small wallpaper preview, falling back to a flat tint without a source."""
        rendered = self._render_pil(*size)
        if rendered is not None:
            return rendered
        return Image.new("RGB", size, _fallback_rgb(is_dark()))


class WallpaperCanvas(tk.Canvas):
    """Canvas with cached cover-fit wallpaper."""

    def __init__(self, master, app, **kw):
        super().__init__(master, highlightthickness=0, bd=0, bg=pick(C["bg"]), **kw)
        self.app = app
        self._bg_item: int | None = None
        self._photo: ImageTk.PhotoImage | None = None
        self._resize_job = None
        self._last_size: tuple[int, int] | None = None
        self._last_offset: tuple[int, int] | None = None
        self._bg_dirty = True
        self._glass_dirty = False
        self.bind("<Configure>", self._on_configure)
        self.bind("<Destroy>", self._on_canvas_destroy, add="+")
        app.on_theme_change(self.refresh_backdrop)

    def _cancel_resize_job(self) -> None:
        """Cancel a pending debounced resize render, if any."""
        if self._resize_job:
            try:
                self.after_cancel(self._resize_job)
            except Exception:
                pass
            self._resize_job = None

    def _on_canvas_destroy(self, ev) -> None:
        if ev.widget is not self:
            return
        self._cancel_resize_job()

    def _on_configure(self, ev) -> None:
        if ev.widget is not self:
            return
        sz = (ev.width, ev.height)
        if self._bg_item is not None and not self._bg_dirty and sz == self._last_size:
            return
        self._last_size = sz
        self._cancel_resize_job()
        if self._bg_item is None or self._bg_dirty:
            self._render_bg()
        else:
            self._resize_job = self.after(_RESIZE_DEBOUNCE_MS, self._render_bg)

    def refresh_backdrop(self, force: bool = False) -> None:
        """Re-render the wallpaper after a theme change; offscreen pages defer until navigated to."""
        if not self.winfo_exists():
            return
        self.configure(bg=pick(C["bg"]))
        self._bg_dirty = True
        # Defer offscreen hidden pages until navigated to (avoids stalling theme switches)
        if not force and self is not getattr(self.app, "lock_screen", None):
            try:
                if self.winfo_y() >= _OFFSCREEN_Y:
                    return
            except tk.TclError:
                return
        self._render_bg()

    def _window_extent(self, w: int, h: int) -> tuple[int, int]:
        """Return the window size to render against, falling back to the canvas size."""
        try:
            app_w = self.app.winfo_width()
            app_h = self.app.winfo_height()
        except Exception:
            app_w, app_h = w, h
        win_w = app_w if app_w >= _MIN_BG_EDGE else w
        win_h = app_h if app_h >= _MIN_BG_EDGE else h
        return win_w, win_h

    def _bg_offset(self, w: int, h: int, win_w: int, win_h: int) -> tuple[int, int]:
        """Return the canvas offset within the window, aligning by root position when mapped."""
        if self is getattr(self.app, "lock_screen", None) or w >= win_w - _EDGE_TOLERANCE:
            return 0, 0
        offset_x = max(0, win_w - w)
        offset_y = max(0, win_h - h)
        try:
            if self.winfo_ismapped() and self.app.winfo_ismapped():
                rx = self.winfo_rootx() - self.app.winfo_rootx()
                ry = self.winfo_rooty() - self.app.winfo_rooty()
                if 0 <= rx <= win_w:
                    offset_x = rx
                if 0 <= ry <= win_h:
                    offset_y = ry
        except Exception:
            pass
        return offset_x, offset_y

    def _clear_bg(self) -> None:
        """Remove the wallpaper item and reset the cached background state."""
        if self._bg_item is not None:
            self.delete(self._bg_item)
            self._bg_item = None
        self._photo = None
        self._last_offset = None
        self._bg_dirty = False

    def _place_photo(self, photo: ImageTk.PhotoImage, offset_x: int, offset_y: int) -> None:
        """Create or move the wallpaper image item below every other canvas item."""
        if self._bg_item is None:
            self._bg_item = self.create_image(-offset_x, -offset_y, anchor="nw", image=photo)
        else:
            self.coords(self._bg_item, -offset_x, -offset_y)
            self.itemconfigure(self._bg_item, image=photo)
        self.tag_lower(self._bg_item)

    def _render_bg(self) -> None:
        self._resize_job = None
        if not self.winfo_exists():
            return
        w, h = self.winfo_width(), self.winfo_height()
        if w < _MIN_BG_EDGE or h < _MIN_BG_EDGE:
            return
        win_w, win_h = self._window_extent(w, h)
        photo = self.app.backdrop.get_photo(win_w, win_h)
        if photo is None:
            self._clear_bg()
            return
        offset_x, offset_y = self._bg_offset(w, h, win_w, win_h)
        if (
            self._bg_item is not None
            and photo is self._photo
            and self._last_offset == (offset_x, offset_y)
            and not self._bg_dirty
        ):
            return
        self._photo = photo
        self._last_offset = (offset_x, offset_y)
        self._bg_dirty = False
        self._place_photo(photo, offset_x, offset_y)

    def render_blended_bg(self, dark_t: float) -> None:
        """Update canvas tint and blended wallpaper image for one theme-morph frame."""
        if not self.winfo_exists():
            return
        self.configure(bg=pick(C["bg"]))
        w, h = self.winfo_width(), self.winfo_height()
        if w < _MIN_BG_EDGE or h < _MIN_BG_EDGE:
            return
        win_w, win_h = self._window_extent(w, h)
        photo = self.app.backdrop.get_blended_photo(win_w, win_h, dark_t)
        if photo is None:
            return
        offset_x, offset_y = self._last_offset if self._last_offset is not None else (0, 0)
        self._photo = photo
        self._bg_dirty = True
        self._place_photo(photo, offset_x, offset_y)
