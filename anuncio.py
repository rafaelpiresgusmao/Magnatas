"""Ferramenta interativa para criar e publicar anúncios."""

import copy
import json
import os
import re
from urllib.parse import urlparse

import discord
from discord import app_commands


MODELS_FILE = "anuncio_modelos.json"
MAX_MODELS = 5
MAX_LINK_BUTTONS = 5
DEFAULT_COLOR = "FF2020"


def load_models() -> dict:
    if not os.path.exists(MODELS_FILE):
        return {}
    with open(MODELS_FILE, "r", encoding="utf-8") as file:
        data = json.load(file)
    if not isinstance(data, dict):
        raise ValueError(f"O arquivo {MODELS_FILE} precisa conter um objeto JSON.")
    return data


def save_models(models: dict) -> None:
    with open(MODELS_FILE, "w", encoding="utf-8") as file:
        json.dump(models, file, ensure_ascii=False, indent=2)


MODELS = load_models()


def new_draft() -> dict:
    return {
        "mode": "container",
        "title": "",
        "description": "",
        "image_url": "",
        "color": DEFAULT_COLOR,
        "separator": True,
        "title_size": "medium",
        "channel_id": None,
        "mention": "",
        "buttons": [],
    }


def _valid_http_url(value: str) -> bool:
    try:
        parsed = urlparse(value)
    except ValueError:
        return False
    return (
        parsed.scheme in ("http", "https")
        and bool(parsed.hostname)
        and not any(character.isspace() for character in value)
    )


def _embed_color(draft: dict):
    color = str(draft.get("color", "")).strip().lstrip("#")
    return discord.Color(int(color, 16)) if re.fullmatch(r"[0-9a-fA-F]{6}", color) else None


def _link_buttons(draft: dict) -> list[discord.ui.Button]:
    return [
        discord.ui.Button(
            label=entry["label"],
            style=discord.ButtonStyle.link,
            url=entry["url"],
            emoji=entry.get("emoji") or None,
        )
        for entry in draft.get("buttons", [])
    ]


def _announcement_allowed_mentions(draft: dict, guild: discord.Guild) -> discord.AllowedMentions:
    mention = draft.get("mention", "").strip()
    if not mention:
        return discord.AllowedMentions.none()
    match = re.fullmatch(r"<@&(\d+)>|<@!?(\d+)>", mention)
    if match is None:
        raise ValueError("A menção salva não é válida. Configure-a novamente.")
    role_id, user_id = match.groups()
    if role_id:
        role = guild.get_role(int(role_id))
        if role is None:
            raise ValueError("O cargo mencionado não existe mais neste servidor.")
        return discord.AllowedMentions(everyone=False, users=False, roles=[role])
    member = guild.get_member(int(user_id))
    if member is None:
        raise ValueError("O membro mencionado não está mais disponível neste servidor.")
    return discord.AllowedMentions(everyone=False, users=[member], roles=False)


def build_announcement_embed(
    draft: dict,
    guild: discord.Guild,
    author: discord.abc.User,
) -> discord.Embed:
    title = draft.get("title", "").strip()
    description = draft.get("description", "").strip()
    embed = discord.Embed(
        title=f"📢 {title}" if title else "📢 Novidade",
        description=description or None,
        color=_embed_color(draft),
        timestamp=discord.utils.utcnow(),
    )
    embed.set_author(name=guild.name)
    if guild.icon:
        embed.set_author(name=guild.name, icon_url=guild.icon.url)
    if draft.get("image_url"):
        embed.set_image(url=draft["image_url"])
    embed.set_footer(text=f"Publicado por {author.display_name}")
    return embed


def _render_content(draft: dict) -> str:
    title = draft.get("title", "").strip()
    description = draft.get("description", "").strip()
    heading = f"📢 **{title}**" if title else ""
    return "\n\n".join(part for part in (heading, description) if part)


def build_announcement_payload(
    draft: dict,
    guild: discord.Guild,
    author: discord.abc.User,
):
    buttons = _link_buttons(draft)
    mention = draft.get("mention", "").strip()
    allowed_mentions = _announcement_allowed_mentions(draft, guild)
    content = f"{mention}\n\n" if mention else ""

    if draft.get("mode") == "simple":
        content += _render_content(draft)
        if draft.get("image_url"):
            content += f"\n\n{draft['image_url']}"
        view = discord.ui.View(timeout=None)
        for button in buttons:
            view.add_item(button)
        return {"content": content, "view": view if buttons else None, "allowed_mentions": allowed_mentions}

    if draft.get("mode") == "embed":
        embed = build_announcement_embed(draft, guild, author)
        view = discord.ui.View(timeout=None)
        for button in buttons:
            view.add_item(button)
        return {
            "content": content or None,
            "embed": embed,
            "view": view if buttons else None,
            "allowed_mentions": allowed_mentions,
        }

    view = discord.ui.LayoutView(timeout=None)
    children = []
    title = draft.get("title", "").strip()
    description = draft.get("description", "").strip()
    if title:
        heading = f"# 📢 {title}" if draft.get("title_size") == "large" else f"## 📢 {title}"
        children.append(discord.ui.TextDisplay(heading))
    if draft.get("separator", True) and children:
        children.append(discord.ui.Separator())
    if description:
        children.append(discord.ui.TextDisplay(description))
    if draft.get("image_url"):
        children.append(
            discord.ui.MediaGallery(
                discord.MediaGalleryItem(draft["image_url"])
            )
        )
    children.append(
        discord.ui.TextDisplay(
            f"*{guild.name} · {author.display_name} · {discord.utils.format_dt(discord.utils.utcnow(), style='f')}*"
        )
    )
    if mention:
        children.insert(0, discord.ui.TextDisplay(mention))
    if buttons:
        children.append(discord.ui.ActionRow(*buttons))
    view.add_item(
        discord.ui.Container(
            *children,
            accent_colour=_embed_color(draft),
        )
    )
    return {"view": view, "allowed_mentions": allowed_mentions}


async def _mention_for_guild(value: str, guild: discord.Guild) -> str | None:
    text = value.strip()
    if not text:
        return ""
    match = re.fullmatch(r"<@&(\d+)>|<@!?(\d+)>|(\d+)", text)
    if not match:
        return None
    role_id, user_id, raw_id = match.groups()
    if role_id:
        return f"<@&{role_id}>" if guild.get_role(int(role_id)) else None
    member_id = int(user_id or raw_id)
    member = guild.get_member(member_id)
    if member is None:
        try:
            member = await guild.fetch_member(member_id)
        except discord.NotFound:
            return None
    return f"<@{member_id}>" if member else None


def build_editor_embed(draft: dict, guild: discord.Guild) -> discord.Embed:
    mode_names = {
        "simple": "Mensagem simples",
        "embed": "Embed",
        "container": "Container",
    }
    channel_id = draft.get("channel_id")
    channel = guild.get_channel(channel_id) if channel_id else None
    channel_text = channel.mention if channel else "nenhum — escolha antes de enviar"
    title = draft.get("title", "").strip() or "sem título"
    description = draft.get("description", "").strip() or "vazia"
    image_text = "Configurada" if draft.get("image_url") else "Nenhuma imagem"
    mention_text = draft.get("mention", "").strip() or "ninguém"
    button_count = len(draft.get("buttons", []))
    color_text = f"#{draft['color']}" if draft.get("color") else "sem cor"
    separator_text = "Separadores" if draft.get("separator", True) else "Sem separadores"
    size_text = "Título grande" if draft.get("title_size") == "large" else "Título médio"

    embed = discord.Embed(
        title="📋 Novo anúncio",
        description="Cada mudança fica salva no rascunho · **Pré-visualizar** mostra como vai ficar",
        color=0x2B2D31,
    )
    embed.add_field(
        name="Formato",
        value=mode_names.get(draft.get("mode"), "Container"),
        inline=False,
    )
    embed.add_field(
        name="Texto",
        value=f"**{title}**\nDescrição · {description[:160]}",
        inline=False,
    )
    embed.add_field(name="Imagem", value=image_text, inline=True)
    embed.add_field(
        name="Aparência",
        value=f"{color_text} · {separator_text} · {size_text}",
        inline=True,
    )
    embed.add_field(
        name=f"Botões de link · {button_count}/{MAX_LINK_BUTTONS}",
        value="Ficam abaixo do anúncio e podem ter emoji." if not button_count else
        "\n".join(f"• {entry['label']}" for entry in draft["buttons"]),
        inline=False,
    )
    embed.add_field(
        name="Envio",
        value=f"Canal · {channel_text}\nMenção · {mention_text}",
        inline=False,
    )
    if not title and not draft.get("description", "").strip():
        hint = "Para enviar, escreva um título ou uma descrição"
    else:
        hint = "Confira a prévia antes de publicar"
    if not channel:
        hint += " · escolha o canal"
    embed.set_footer(text=hint)
    return embed


def _user_can_use(interaction: discord.Interaction, owner_id: int) -> bool:
    return interaction.user.id == owner_id


class AnnouncementTextModal(discord.ui.Modal, title="Editar texto"):
    title_input = discord.ui.TextInput(
        label="Título",
        placeholder="Exemplo: Uma novidade chegou!",
        max_length=250,
        required=False,
    )
    description_input = discord.ui.TextInput(
        label="Descrição",
        placeholder="Conte o que há de novo...",
        style=discord.TextStyle.paragraph,
        max_length=4000,
        required=False,
    )

    def __init__(self, draft: dict, owner_id: int):
        super().__init__()
        self.draft = draft
        self.owner_id = owner_id
        if draft.get("title"):
            self.title_input.default = draft["title"]
        if draft.get("description"):
            self.description_input.default = draft["description"]

    async def on_submit(self, interaction: discord.Interaction):
        if not _user_can_use(interaction, self.owner_id):
            await interaction.response.send_message("Este rascunho pertence a outra pessoa.", ephemeral=True)
            return
        self.draft["title"] = str(self.title_input.value).strip()
        self.draft["description"] = str(self.description_input.value).strip()
        await _send_editor(interaction, self.draft, self.owner_id)


class AnnouncementImageModal(discord.ui.Modal, title="Imagem do anúncio"):
    image_input = discord.ui.TextInput(
        label="URL da imagem",
        placeholder="https://exemplo.com/imagem.png (vazio para remover)",
        max_length=2000,
        required=False,
    )

    def __init__(self, draft: dict, owner_id: int):
        super().__init__()
        self.draft = draft
        self.owner_id = owner_id
        if draft.get("image_url"):
            self.image_input.default = draft["image_url"]

    async def on_submit(self, interaction: discord.Interaction):
        if not _user_can_use(interaction, self.owner_id):
            await interaction.response.send_message("Este rascunho pertence a outra pessoa.", ephemeral=True)
            return
        image_url = str(self.image_input.value).strip()
        if image_url and not _valid_http_url(image_url):
            await interaction.response.send_message(
                "Informe uma URL de imagem válida começando com http:// ou https://.",
                ephemeral=True,
            )
            return
        self.draft["image_url"] = image_url
        await _send_editor(interaction, self.draft, self.owner_id)


class AnnouncementAppearanceModal(discord.ui.Modal, title="Aparência do anúncio"):
    color_input = discord.ui.TextInput(
        label="Cor em hexadecimal",
        placeholder="#FF2020 ou vazio para sem cor",
        max_length=7,
        required=False,
    )
    separator_input = discord.ui.TextInput(
        label="Separadores (sim/não)",
        default="sim",
        max_length=3,
    )
    title_size_input = discord.ui.TextInput(
        label="Tamanho do título (médio/grande)",
        default="médio",
        max_length=10,
    )

    def __init__(self, draft: dict, owner_id: int):
        super().__init__()
        self.draft = draft
        self.owner_id = owner_id
        self.color_input.default = f"#{draft['color']}" if draft.get("color") else ""
        self.separator_input.default = "sim" if draft.get("separator", True) else "não"
        self.title_size_input.default = "grande" if draft.get("title_size") == "large" else "médio"

    async def on_submit(self, interaction: discord.Interaction):
        if not _user_can_use(interaction, self.owner_id):
            await interaction.response.send_message("Este rascunho pertence a outra pessoa.", ephemeral=True)
            return
        color = str(self.color_input.value).strip().lstrip("#")
        if color and not re.fullmatch(r"[0-9a-fA-F]{6}", color):
            await interaction.response.send_message(
                "A cor precisa estar no formato hexadecimal de seis caracteres, como #FF2020.",
                ephemeral=True,
            )
            return
        separator = str(self.separator_input.value).strip().casefold()
        if separator not in ("sim", "não", "nao"):
            await interaction.response.send_message("Separadores deve ser sim ou não.", ephemeral=True)
            return
        title_size = str(self.title_size_input.value).strip().casefold()
        if title_size not in ("médio", "medio", "grande"):
            await interaction.response.send_message("O título deve ser médio ou grande.", ephemeral=True)
            return
        self.draft["color"] = color.upper()
        self.draft["separator"] = separator == "sim"
        self.draft["title_size"] = "large" if title_size == "grande" else "medium"
        await _send_editor(interaction, self.draft, self.owner_id)


class AnnouncementLinksModal(discord.ui.Modal, title="Botões de link"):
    links_input = discord.ui.TextInput(
        label="Um botão por linha: rótulo | URL | emoji",
        placeholder="Abrir novidades | https://exemplo.com | ✨",
        style=discord.TextStyle.paragraph,
        max_length=2000,
        required=False,
    )

    def __init__(self, draft: dict, owner_id: int):
        super().__init__()
        self.draft = draft
        self.owner_id = owner_id
        if draft.get("buttons"):
            self.links_input.default = "\n".join(
                f"{entry['label']} | {entry['url']} | {entry.get('emoji', '')}"
                for entry in draft["buttons"]
            )

    async def on_submit(self, interaction: discord.Interaction):
        if not _user_can_use(interaction, self.owner_id):
            await interaction.response.send_message("Este rascunho pertence a outra pessoa.", ephemeral=True)
            return
        entries = []
        lines = [line.strip() for line in str(self.links_input.value).splitlines() if line.strip()]
        if len(lines) > MAX_LINK_BUTTONS:
            await interaction.response.send_message(
                f"Você pode configurar no máximo {MAX_LINK_BUTTONS} botões.",
                ephemeral=True,
            )
            return
        for line in lines:
            parts = [part.strip() for part in line.split("|", 2)]
            if len(parts) < 2 or not parts[0] or len(parts[0]) > 80 or not _valid_http_url(parts[1]):
                await interaction.response.send_message(
                    f"Linha inválida: **{line[:100]}**. Use `rótulo | https://url | emoji`.",
                    ephemeral=True,
                )
                return
            emoji = parts[2] if len(parts) == 3 else ""
            try:
                button = discord.ui.Button(
                    label=parts[0],
                    style=discord.ButtonStyle.link,
                    url=parts[1],
                    emoji=emoji or None,
                )
                button.to_component_dict()
            except (TypeError, ValueError):
                await interaction.response.send_message(
                    f"O emoji do botão **{parts[0]}** não é válido.",
                    ephemeral=True,
                )
                return
            entries.append({"label": parts[0], "url": parts[1], "emoji": emoji})
        self.draft["buttons"] = entries
        await _send_editor(interaction, self.draft, self.owner_id)


class AnnouncementMentionModal(discord.ui.Modal, title="Menção opcional"):
    mention_input = discord.ui.TextInput(
        label="ID ou menção de cargo/membro",
        placeholder="Exemplo: @Novidades (vazio para não mencionar)",
        max_length=100,
        required=False,
    )

    def __init__(self, draft: dict, owner_id: int):
        super().__init__()
        self.draft = draft
        self.owner_id = owner_id
        if draft.get("mention"):
            self.mention_input.default = draft["mention"]

    async def on_submit(self, interaction: discord.Interaction):
        if not _user_can_use(interaction, self.owner_id):
            await interaction.response.send_message("Este rascunho pertence a outra pessoa.", ephemeral=True)
            return
        if interaction.guild is None:
            await interaction.response.send_message("Use este formulário dentro de um servidor.", ephemeral=True)
            return
        try:
            mention = await _mention_for_guild(str(self.mention_input.value), interaction.guild)
        except discord.HTTPException:
            await interaction.response.send_message(
                "Não foi possível validar o membro agora. Tente novamente em instantes.",
                ephemeral=True,
            )
            return
        if mention is None:
            await interaction.response.send_message(
                "A menção precisa ser de um cargo ou membro deste servidor.",
                ephemeral=True,
            )
            return
        self.draft["mention"] = mention
        await _send_editor(interaction, self.draft, self.owner_id)


class AnnouncementSaveModal(discord.ui.Modal, title="Salvar modelo"):
    name_input = discord.ui.TextInput(
        label="Nome do modelo",
        placeholder="Exemplo: Novidade semanal",
        max_length=80,
    )

    def __init__(self, draft: dict, owner_id: int):
        super().__init__()
        self.draft = draft
        self.owner_id = owner_id

    async def on_submit(self, interaction: discord.Interaction):
        if not _user_can_use(interaction, self.owner_id):
            await interaction.response.send_message("Este rascunho pertence a outra pessoa.", ephemeral=True)
            return
        if interaction.guild is None:
            await interaction.response.send_message("Use este formulário dentro de um servidor.", ephemeral=True)
            return
        name = str(self.name_input.value).strip()
        guild_models = MODELS.setdefault(str(interaction.guild.id), {})
        if name not in guild_models and len(guild_models) >= MAX_MODELS:
            await interaction.response.send_message(
                f"Este servidor já tem {MAX_MODELS} modelos. Apague um modelo antes de salvar outro.",
                ephemeral=True,
            )
            return
        guild_models[name] = copy.deepcopy(self.draft)
        save_models(MODELS)
        await _send_editor(interaction, self.draft, self.owner_id, confirmation=f"Modelo **{name}** salvo.")


class AnnouncementModeSelect(discord.ui.Select):
    def __init__(self, selected_mode: str):
        labels = (
            ("Mensagem simples", "simple", "💬"),
            ("Embed", "embed", "🧩"),
            ("Container", "container", "📦"),
        )
        super().__init__(
            placeholder="Escolha o formato do anúncio...",
            row=0,
            options=[
                discord.SelectOption(
                    label=label,
                    value=value,
                    emoji=emoji,
                    default=value == selected_mode,
                )
                for label, value, emoji in labels
            ],
        )

    async def callback(self, interaction: discord.Interaction):
        editor: AnnouncementEditorView = self.view
        if not _user_can_use(interaction, editor.owner_id):
            await interaction.response.send_message("Este rascunho pertence a outra pessoa.", ephemeral=True)
            return
        editor.draft["mode"] = self.values[0]
        await interaction.response.edit_message(
            embed=build_editor_embed(editor.draft, interaction.guild),
            view=AnnouncementEditorView(editor.draft, editor.owner_id),
        )


class AnnouncementChannelSelect(discord.ui.ChannelSelect):
    def __init__(self):
        super().__init__(
            placeholder="Escolha o canal onde o anúncio será enviado...",
            channel_types=[discord.ChannelType.text, discord.ChannelType.news],
            min_values=1,
            max_values=1,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction):
        editor: AnnouncementEditorView = self.view
        if not _user_can_use(interaction, editor.owner_id):
            await interaction.response.send_message("Este rascunho pertence a outra pessoa.", ephemeral=True)
            return
        channel = self.values[0]
        editor.draft["channel_id"] = channel.id
        await interaction.response.edit_message(
            embed=build_editor_embed(editor.draft, interaction.guild),
            view=AnnouncementEditorView(editor.draft, editor.owner_id),
        )


class AnnouncementEditorView(discord.ui.View):
    def __init__(self, draft: dict, owner_id: int):
        super().__init__(timeout=600)
        self.draft = draft
        self.owner_id = owner_id
        self.add_item(AnnouncementModeSelect(draft.get("mode", "container")))
        self.add_item(AnnouncementChannelSelect())

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if _user_can_use(interaction, self.owner_id):
            return True
        await interaction.response.send_message("Este rascunho pertence a outra pessoa.", ephemeral=True)
        return False

    @discord.ui.button(label="Editar texto", style=discord.ButtonStyle.primary, emoji="✏️", row=2)
    async def edit_text(self, interaction: discord.Interaction, _button: discord.ui.Button):
        await interaction.response.send_modal(AnnouncementTextModal(self.draft, self.owner_id))

    @discord.ui.button(label="Imagem", style=discord.ButtonStyle.secondary, emoji="🖼️", row=2)
    async def edit_image(self, interaction: discord.Interaction, _button: discord.ui.Button):
        await interaction.response.send_modal(AnnouncementImageModal(self.draft, self.owner_id))

    @discord.ui.button(label="Aparência", style=discord.ButtonStyle.secondary, emoji="🖌️", row=2)
    async def edit_appearance(self, interaction: discord.Interaction, _button: discord.ui.Button):
        await interaction.response.send_modal(AnnouncementAppearanceModal(self.draft, self.owner_id))

    @discord.ui.button(label="Botões de link", style=discord.ButtonStyle.secondary, emoji="➕", row=3)
    async def edit_links(self, interaction: discord.Interaction, _button: discord.ui.Button):
        await interaction.response.send_modal(AnnouncementLinksModal(self.draft, self.owner_id))

    @discord.ui.button(label="Menção", style=discord.ButtonStyle.secondary, emoji="🔔", row=3)
    async def edit_mention(self, interaction: discord.Interaction, _button: discord.ui.Button):
        await interaction.response.send_modal(AnnouncementMentionModal(self.draft, self.owner_id))

    @discord.ui.button(label="Pré-visualizar", style=discord.ButtonStyle.secondary, emoji="👁️", row=3)
    async def preview(self, interaction: discord.Interaction, _button: discord.ui.Button):
        if interaction.guild is None:
            await interaction.response.send_message("Use este painel dentro de um servidor.", ephemeral=True)
            return
        if not self.draft.get("title", "").strip() and not self.draft.get("description", "").strip():
            await interaction.response.send_message(
                "Escreva um título ou uma descrição para pré-visualizar o anúncio.",
                ephemeral=True,
            )
            return
        try:
            payload = build_announcement_payload(self.draft, interaction.guild, interaction.user)
        except ValueError as error:
            await interaction.response.send_message(str(error), ephemeral=True)
            return
        await interaction.response.send_message(
            content=payload.get("content"),
            embed=payload.get("embed"),
            view=payload["view"],
            allowed_mentions=payload["allowed_mentions"],
            ephemeral=True,
        )

    @discord.ui.button(label="Salvar modelo", style=discord.ButtonStyle.secondary, emoji="🔖", row=3)
    async def save_model(self, interaction: discord.Interaction, _button: discord.ui.Button):
        await interaction.response.send_modal(AnnouncementSaveModal(self.draft, self.owner_id))

    @discord.ui.button(label="Enviar", style=discord.ButtonStyle.success, emoji="✅", row=4)
    async def send_announcement(self, interaction: discord.Interaction, _button: discord.ui.Button):
        if interaction.guild is None:
            await interaction.response.send_message("Use este painel dentro de um servidor.", ephemeral=True)
            return
        title = self.draft.get("title", "").strip()
        description = self.draft.get("description", "").strip()
        if not title and not description:
            await interaction.response.send_message(
                "Escreva um título ou uma descrição antes de enviar.",
                ephemeral=True,
            )
            return
        channel_id = self.draft.get("channel_id")
        channel = interaction.guild.get_channel(channel_id) if channel_id else None
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message(
                "Escolha um canal de texto antes de enviar o anúncio.",
                ephemeral=True,
            )
            return
        try:
            payload = build_announcement_payload(self.draft, interaction.guild, interaction.user)
        except ValueError as error:
            await interaction.response.send_message(str(error), ephemeral=True)
            return
        try:
            message = await channel.send(**payload)
        except discord.Forbidden:
            await interaction.response.send_message(
                f"Não tenho permissão para publicar em {channel.mention}.",
                ephemeral=True,
            )
            return
        except discord.HTTPException as error:
            await interaction.response.send_message(
                f"O Discord recusou o anúncio: {error}",
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            f"Anúncio publicado em {channel.mention}: {message.jump_url}",
            ephemeral=True,
        )


class AnnouncementHomeView(discord.ui.View):
    def __init__(self, guild_id: int, owner_id: int):
        super().__init__(timeout=300)
        self.guild_id = str(guild_id)
        self.owner_id = owner_id
        saved_models = MODELS.get(self.guild_id, {})
        if saved_models:
            options = [
                discord.SelectOption(label=name[:100], value=name)
                for name in list(saved_models)[:MAX_MODELS]
            ]
            self.add_item(AnnouncementSavedModelSelect(self.guild_id, owner_id, options))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if _user_can_use(interaction, self.owner_id):
            return True
        await interaction.response.send_message("Este painel pertence a outra pessoa.", ephemeral=True)
        return False

    @discord.ui.button(label="Novo anúncio", style=discord.ButtonStyle.primary, emoji="➕", row=0)
    async def new_announcement(self, interaction: discord.Interaction, _button: discord.ui.Button):
        draft = new_draft()
        await interaction.response.send_message(
            embed=build_editor_embed(draft, interaction.guild),
            view=AnnouncementEditorView(draft, self.owner_id),
            ephemeral=True,
        )

    @discord.ui.button(label="Editar enviado", style=discord.ButtonStyle.secondary, emoji="🗣️", disabled=True, row=0)
    async def edit_sent(self, interaction: discord.Interaction, _button: discord.ui.Button):
        await interaction.response.send_message("Não há anúncios enviados para editar.", ephemeral=True)


class AnnouncementSavedModelSelect(discord.ui.Select):
    def __init__(self, guild_id: str, owner_id: int, options: list[discord.SelectOption]):
        super().__init__(
            placeholder="Carregar um modelo salvo...",
            min_values=1,
            max_values=1,
            options=options,
            row=1,
        )
        self.guild_id = guild_id
        self.owner_id = owner_id

    async def callback(self, interaction: discord.Interaction):
        if not _user_can_use(interaction, self.owner_id):
            await interaction.response.send_message("Este painel pertence a outra pessoa.", ephemeral=True)
            return
        model_name = self.values[0]
        model = MODELS.get(self.guild_id, {}).get(model_name)
        if model is None:
            await interaction.response.send_message("O modelo salvo não foi encontrado.", ephemeral=True)
            return
        draft = copy.deepcopy(model)
        await interaction.response.send_message(
            content=f"Modelo **{model_name}** carregado. Você pode ajustar o rascunho antes de publicar.",
            embed=build_editor_embed(draft, interaction.guild),
            view=AnnouncementEditorView(draft, self.owner_id),
            ephemeral=True,
        )


async def _send_editor(
    interaction: discord.Interaction,
    draft: dict,
    owner_id: int,
    confirmation: str | None = None,
) -> None:
    if interaction.guild is None:
        await interaction.response.send_message("Use este painel dentro de um servidor.", ephemeral=True)
        return
    await interaction.response.send_message(
        content=confirmation,
        embed=build_editor_embed(draft, interaction.guild),
        view=AnnouncementEditorView(draft, owner_id),
        ephemeral=True,
    )


def setup(bot, only_bot_owner):
    @bot.tree.command(name="anunciar", description="Cria e publica um anúncio de novidade")
    @app_commands.check(only_bot_owner)
    async def anunciar(interaction: discord.Interaction):
        if interaction.guild is None:
            await interaction.response.send_message(
                "Este comando só pode ser usado dentro de um servidor.",
                ephemeral=True,
            )
            return
        guild_models = MODELS.get(str(interaction.guild.id), {})
        embed = discord.Embed(
            title="🔔 Anúncios",
            description=(
                "Mensagem simples, Embed ou Container · botões de link com emoji · menção opcional\n\n"
                f"**Modelos salvos · {len(guild_models)}/{MAX_MODELS}**\n"
                "Monte um anúncio e toque em **Salvar modelo** para reutilizar depois."
            ),
            color=0x2B2D31,
        )
        await interaction.response.send_message(
            embed=embed,
            view=AnnouncementHomeView(interaction.guild.id, interaction.user.id),
            ephemeral=True,
        )

    return anunciar
