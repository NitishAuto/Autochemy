"""
About Us Module for AutoChemy
Combines Team and Donate information.
"""

import tkinter as tk
from tkinter import ttk
import os

from modules.base_module import BaseModule
try:
    from modules import ui_icons
except ImportError:
    ui_icons = None  # type: ignore


class AboutUsModule(BaseModule):
    """Combined Team and Donation module."""

    def get_name(self) -> str:
        return "About us"

    def get_icon(self) -> str:
        return "✨"

    def create_ui(self):
        self.main_frame = ttk.Frame(self.parent_frame)
        
        try:
            self.bg_col = ttk.Style().lookup("TFrame", "background") or "#f1f5f9"
        except Exception:
            self.bg_col = "#f1f5f9"
            
        # Add a canvas with a scrollbar in case the content gets too long
        self.canvas = tk.Canvas(self.main_frame, bg=self.bg_col, highlightthickness=0)
        self.scrollbar = ttk.Scrollbar(self.main_frame, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        
        # We need a frame inside the canvas to allow smooth scrolling of the custom drawings
        # Wait, since we are using canvas.create_polygon, we can just update the canvas scrollregion
        

        self.btn_cite = ttk.Button(
            self.canvas,
            text="Help us",
            command=self._on_cite_click,
            style="Accent.TButton"
        )
        
        self.btn_report = ttk.Button(
            self.canvas,
            text="Report Bug / Request Feature",
            command=self._on_report_click,
            style="Accent.TButton"
        )

        self.btn_join = ttk.Button(
            self.canvas,
            text="Join Us · autochemy.xyz@gmail.com",
            command=self._on_join_click,
            style="Accent.TButton"
        )

        self.btn_collaborate = ttk.Button(
            self.canvas,
            text="Collaborate · autochemy.xyz@gmail.com",
            command=self._on_collaborate_click,
            style="Accent.TButton"
        )
        
        self.canvas.bind("<Configure>", self._on_resize)
        self._draw_layout(1000, 1000)

    def activate(self):
        super().activate()
        from modules import ui_kit
        ui_kit.bind_mousewheel(self.canvas, self._on_mousewheel, bind_all=True)
        
    def _on_mousewheel(self, event):
        if self.is_active:
            from modules import ui_kit
            steps = ui_kit.wheel_steps(event)
            if steps:
                self.canvas.yview_scroll(steps, "units")

    def _rounded(self, x1, y1, x2, y2, r):
        return [
            x1+r, y1, x1+r, y1, x2-r, y1, x2-r, y1, x2, y1, x2, y1+r, x2, y1+r,
            x2, y2-r, x2, y2-r, x2, y2, x2-r, y2, x2-r, y2, x1+r, y2, x1+r, y2,
            x1, y2, x1, y2-r, x1, y2-r, x1, y1+r, x1, y1+r, x1, y1
        ]

    def _on_resize(self, event):
        self._draw_layout(event.width, event.height)

    def _draw_layout(self, w, h):
        for child in getattr(self, "_team_widgets", ()):
            try:
                child.destroy()
            except Exception:
                pass
        self._team_widgets = []
        self.canvas.delete("all")
        
        is_dark = "dark" in str(self.bg_col).lower() or self.bg_col.startswith("#1") or self.bg_col.startswith("#2")
        card_bg = "#1e293b" if is_dark else "#ffffff"
        text_main = "#f8fafc" if is_dark else "#0f172a"
        text_sub = "#cbd5e1" if is_dark else "#475569"
        accent_col = "#3b82f6" if is_dark else "#2563eb"
        
        max_card_w = 1200
        # Give a little extra margin for the scrollbar
        card_w = min(w - 120, max_card_w)
        cx = w / 2
        
        y_cursor = 40
        
        logo_max_w = int(min(max(card_w - 80, 320), 560) * 0.7)
        logo_img = self._ensure_logo(logo_max_w)

        if logo_img:
            self.canvas.create_image(
                cx, y_cursor,
                image=logo_img,
                anchor=tk.N
            )
            y_cursor += logo_img.height() + 24
        else:
            shield_ico = ui_icons.get_icon("shield", self.canvas, 48) if ui_icons is not None else None
            if shield_ico is not None:
                self.canvas._shield_icon = shield_ico  # type: ignore[attr-defined]
                self.canvas.create_image(cx, y_cursor, image=shield_ico, anchor=tk.N)
            else:
                self.canvas.create_text(
                    cx, y_cursor,
                    text="◈",
                    font=("Segoe UI", 48),
                    justify=tk.CENTER,
                    anchor=tk.N
                )
            y_cursor += 80
        
        if not hasattr(self, "team_images"):
            self._load_team_images()

        team_card = {
            "title": "The AutoChemy Team",
            "type": "team",
            "body": "",
        }
        info_cards = [
            {
                "title": "Motivated by Science",
                "body": "Built by young researchers to support the scientific community, helping you save time and focus on what matters most: new ideas and science.",
            },
            {
                "title": "Never Settle for Less",
                "body": "We are committed to ensuring you never have to compromise on quality or features.",
            },
            {
                "title": "Feedback & Support",
                "body": "We are researchers and learning developers doing our best to improve AutoChemy. If you find any bugs, scientific inaccuracies, or unexpected results, please report them so we can fix them for everyone.",
                "button": self.btn_report,
            },
            {
                "title": "Share",
                "body": "AutoChemy is free for academic and non-profit use, and its source code is public. We would be thrilled to see it used in workshops to teach computational chemistry, or to help researchers save valuable time. Please share it with others so they can benefit from it too!",
            },
            {
                "title": "Join Us",
                "body": "We are looking for contributors for testing and development. If you would like to contribute to AutoChemy, join us!\n\nEmail: autochemy.xyz@gmail.com",
                "button": self.btn_join,
            },
            {
                "title": "Collaborate with Us",
                "body": "Working on an experimental or computational project, or stuck with a system in AutoChemy? Reach out to discuss computational support, consultations, or a research collaboration.\n\nEmail: autochemy.xyz@gmail.com",
                "button": self.btn_collaborate,
            },
        ]

        def _render_team_card():
            nonlocal y_cursor
            title_id = self.canvas.create_text(
                cx, y_cursor + 22,
                text=team_card["title"],
                font=("Segoe UI", 20, "bold"),
                fill=accent_col,
                width=card_w - 48,
                justify=tk.CENTER,
                anchor=tk.N,
            )
            tb = self.canvas.bbox(title_id)
            title_h = tb[3] - tb[1]
            body_y = y_cursor + 22 + title_h + 14

            elements_to_raise = []
            img_y = body_y + 4
            n_images = max(1, len(self.team_images))
            spacing = 24
            box_w = min(280, max(210, int((card_w - 64 - spacing * max(0, n_images - 1)) / n_images)))
            img_size = 200
            pad_x = 16
            pad_y = 16
            member_bg = "#0f172a" if is_dark else "#f8fafc"
            member_border = "#334155" if is_dark else "#cbd5e1"
            total_w_boxes = n_images * box_w + max(0, n_images - 1) * spacing
            start_x = cx - total_w_boxes / 2 + box_w / 2
            team_block_bottom = img_y + img_size + 80
            member_boxes = []

            for person_i, person in enumerate(self.team_images):
                x = start_x + person_i * (box_w + spacing)
                inner_items = []
                cy_p = img_y + pad_y
                if person["image"]:
                    iid = self.canvas.create_image(x, cy_p, image=person["image"], anchor=tk.N)
                    inner_items.append(iid)
                    cy_p += img_size + 12
                else:
                    cy_p += 18

                name_lbl = tk.Label(
                    self.canvas,
                    text=person["name"],
                    font=("Segoe UI", 12, "bold"),
                    fg=text_main,
                    bg=member_bg,
                    justify=tk.CENTER,
                    wraplength=box_w - 2 * pad_x,
                )
                self._team_widgets.append(name_lbl)
                txt_id = self.canvas.create_window(x, cy_p, window=name_lbl, anchor=tk.N)
                inner_items.append(txt_id)
                self.canvas.update_idletasks()
                nb = self.canvas.bbox(txt_id)
                block_bottom = nb[3] if nb else cy_p + 24

                modules_text = person.get("modules", "")
                if modules_text:
                    mod_lbl = tk.Label(
                        self.canvas,
                        text=modules_text,
                        font=("Segoe UI", 9),
                        fg=text_sub,
                        bg=member_bg,
                        justify=tk.CENTER,
                        wraplength=box_w - 2 * pad_x,
                    )
                    self._team_widgets.append(mod_lbl)
                    mod_id = self.canvas.create_window(x, block_bottom + 6, window=mod_lbl, anchor=tk.N)
                    inner_items.append(mod_id)
                    self.canvas.update_idletasks()
                    mb = self.canvas.bbox(mod_id)
                    if mb:
                        block_bottom = mb[3]

                team_block_bottom = max(team_block_bottom, block_bottom + pad_y)
                member_boxes.append((x, inner_items))

            for x, inner_items in member_boxes:
                bx1 = x - box_w / 2
                by1 = img_y
                bx2 = x + box_w / 2
                by2 = team_block_bottom
                m_pts = self._rounded(bx1, by1, bx2, by2, 12)
                m_poly = self.canvas.create_polygon(
                    m_pts, fill=member_bg, outline=member_border, width=1.5, smooth=True
                )
                elements_to_raise.append(m_poly)
                elements_to_raise.extend(inner_items)

            body_h = (team_block_bottom + 12) - body_y
            card_h = 22 + title_h + 14 + body_h + 24

            x1 = cx - card_w / 2
            y1 = y_cursor
            x2 = cx + card_w / 2
            y2 = y_cursor + card_h

            shadow_pts = self._rounded(x1 + 2, y1 + 4, x2 + 2, y2 + 4, 16)
            self.canvas.create_polygon(
                shadow_pts, fill="#000000" if is_dark else "#e2e8f0", stipple="gray50", smooth=True, outline=""
            )
            pts = self._rounded(x1, y1, x2, y2, 16)
            self.canvas.create_polygon(pts, fill=card_bg, outline=text_sub if is_dark else "#e2e8f0", smooth=True)

            self.canvas.tag_raise(title_id)
            for el in elements_to_raise:
                self.canvas.tag_raise(el)

            y_cursor += card_h + 22

        _render_team_card()

        # Render remaining info cards as half-width side-by-side pairs (or single col on narrow windows)
        col_gap = 22
        two_cols = card_w >= 540
        cols_per_row = 2 if two_cols else 1
        col_w = (card_w - col_gap) / 2 if two_cols else card_w
        row_start_x = cx - card_w / 2

        for idx in range(0, len(info_cards), cols_per_row):
            row_cards = info_cards[idx : idx + cols_per_row]
            placed = []
            row_h = 0.0
            for c_i, card in enumerate(row_cards):
                box_cx = row_start_x + c_i * (col_w + col_gap) + col_w / 2
                inner_pad_x = 24
                title_id = self.canvas.create_text(
                    box_cx, y_cursor + 20,
                    text=card["title"],
                    font=("Segoe UI", 16, "bold"),
                    fill=accent_col,
                    width=max(140, col_w - 2 * inner_pad_x),
                    justify=tk.CENTER,
                    anchor=tk.N,
                )
                tb = self.canvas.bbox(title_id)
                title_h = tb[3] - tb[1]
                body_y = y_cursor + 20 + title_h + 12

                body_id = self.canvas.create_text(
                    box_cx, body_y,
                    text=card["body"],
                    font=("Segoe UI", 11),
                    fill=text_sub,
                    width=max(140, col_w - 2 * inner_pad_x),
                    justify=tk.CENTER,
                    anchor=tk.N,
                )
                bb = self.canvas.bbox(body_id)
                body_h = bb[3] - bb[1]
                c_h = 20 + title_h + 12 + body_h + 24
                if card.get("button"):
                    c_h += 50
                row_h = max(row_h, c_h)
                placed.append((c_i, box_cx, title_id, body_id, card))

            for c_i, box_cx, title_id, body_id, card in placed:
                x1 = row_start_x + c_i * (col_w + col_gap)
                y1 = y_cursor
                x2 = x1 + col_w
                y2 = y_cursor + row_h

                shadow_pts = self._rounded(x1 + 2, y1 + 4, x2 + 2, y2 + 4, 16)
                self.canvas.create_polygon(
                    shadow_pts, fill="#000000" if is_dark else "#e2e8f0", stipple="gray50", smooth=True, outline=""
                )
                pts = self._rounded(x1, y1, x2, y2, 16)
                self.canvas.create_polygon(pts, fill=card_bg, outline=text_sub if is_dark else "#e2e8f0", smooth=True)

                self.canvas.tag_raise(title_id)
                self.canvas.tag_raise(body_id)
                if card.get("button"):
                    self.canvas.create_window(
                        box_cx, y2 - 34,
                        window=card["button"],
                        anchor=tk.CENTER,
                    )

            y_cursor += row_h + 20

        # Update scroll region
        self.canvas.configure(scrollregion=(0, 0, w, y_cursor + 40))



    def _on_cite_click(self):
        import tkinter.messagebox as messagebox
        messagebox.showinfo(
            "Cite Us",
            "Please cite AutoChemy in your publications to support us!"
        )

    def _on_report_click(self):
        import webbrowser
        webbrowser.open("mailto:autochemy.xyz@gmail.com?subject=AutoChemy%20Bug/Feature%20Request")

    def _on_join_click(self):
        import webbrowser
        webbrowser.open("mailto:autochemy.xyz@gmail.com?subject=Join%20AutoChemy%20Testing%20%26%20Development")

    def _on_collaborate_click(self):
        import webbrowser
        webbrowser.open("mailto:autochemy.xyz@gmail.com?subject=Computational%20Collaboration%20with%20AutoChemy")

    def deactivate(self):
        # Unbind scroll wheel when module is deactivated to avoid global event issues
        from modules import ui_kit
        ui_kit.unbind_mousewheel(self.canvas, bind_all=True)
        super().deactivate()

    def _ensure_logo(self, max_width):
        """Load logo at a readable size (sharp PIL resize, not tiny subsample)."""
        max_width = max(280, int(max_width))
        if getattr(self, "_logo_width", None) == max_width and getattr(self, "logo_img", None):
            return self.logo_img

        self._logo_width = max_width
        self.logo_img = None
        logo_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "data",
            "autochemy_logo.png",
        )
        if not os.path.isfile(logo_path):
            return None

        try:
            from PIL import Image, ImageTk

            im = Image.open(logo_path).convert("RGBA")
            w, h = im.size
            if w > max_width:
                nh = max(1, int(h * max_width / w))
                im = im.resize((max_width, nh), Image.Resampling.LANCZOS)
            self.logo_img = ImageTk.PhotoImage(im)
        except Exception:
            try:
                self.logo_img = tk.PhotoImage(file=logo_path)
            except Exception:
                self.logo_img = None
        return self.logo_img

    def _load_team_images(self):
        import os
        try:
            from PIL import Image, ImageTk
        except ImportError:
            self.team_images = [
                {
                    "name": "Nitish Kumar Singh",
                    "image": None,
                    "modules": "Input Creator · PES Plot · xTB · Conformational Analysis · Publication Studio · Orbitals · Excited State",
                },
                {
                    "name": "Saurabh Singh Negi",
                    "image": None,
                    "modules": "Output Viewer · DIA · Orbital Creator · ML",
                },
                {
                    "name": "Anson Thomas",
                    "image": None,
                    "modules": "AutoChemy Materials",
                },
            ]
            return
            
        self.team_images = []
        base_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
        
        profiles = [
            {
                "file": "nitish.jpg",
                "name": "Nitish Kumar Singh",
                "modules": "Input Creator · PES Plot · xTB · Conformational Analysis · Publication Studio · Orbitals · Excited State",
            },
            {
                "file": "saurabh.jpg",
                "name": "Saurabh Singh Negi",
                "modules": "Output Viewer · DIA · Orbital Creator · ML",
            },
            {
                "file": "anson.jpg",
                "name": "Anson Thomas",
                "modules": "AutoChemy Materials",
            },
        ]
        
        size = (200, 200)
        
        for profile in profiles:
            path = os.path.join(base_dir, profile["file"])
            img_tk = None
            if os.path.isfile(path):
                try:
                    img = Image.open(path)
                    
                    # Crop image to square for symmetry
                    w, h = img.size
                    s = min(w, h)
                    img = img.crop(((w-s)//2, (h-s)//2, (w+s)//2, (h+s)//2))
                    
                    img = img.resize(size, Image.LANCZOS)
                    img_tk = ImageTk.PhotoImage(img)
                except Exception as e:
                    print(f"Failed to load {profile['file']}: {e}")
            
            self.team_images.append({
                "name": profile["name"],
                "image": img_tk,
                "modules": profile.get("modules", ""),
            })
