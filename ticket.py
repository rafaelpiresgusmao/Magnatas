"""Painéis, abertura, atendimento e encerramento de tickets do bot."""

import asyncio
import io
import json
import os
import re
import uuid

import discord

PANELS_FILE = "panels.json"
bot = None
TICKET_CREATION_LOCKS = {}


def setup(bot_instance):
    global bot
    bot = bot_instance


def default_panel():
    return {
        "name": "Painel principal",
        "panel": {
            "title": "Central de atendimento",
            "description": "Clique no menu abaixo para abrir um ticket privado.",
            "color": 0x5865F2,
            "image_url": ""
        },
        "ticket": {
            "title": "Atendimento iniciado",
            "image_url": ""
        },
        "log_guild_id": None,
        "log_channel_id": None,
        "evaluation_channel_id": None,
        "evaluation_title": "⭐ Avaliação recebida",
        "evaluation_description": "Avalie o atendimento recebido.",
        "evaluation_color": 0x5865F2,
        "evaluation_thumbnail_url": "",
        "staff_ticket_counts": {},
        "categories": {
            "Suporte": {
                "role_id": None,
                "description": "Ajuda geral",
                "channel_category_id": None,
                "emoji_id": None
            }
        }
    }


def load_panels():
    if not os.path.exists(PANELS_FILE):
        panels = {"default": default_panel()}
        save_panels(panels)
        return panels
    try:
        with open(PANELS_FILE, "r", encoding="utf-8") as file:
            panels = json.load(file)
        for panel in panels.values():
            panel.setdefault("log_guild_id", None)
            panel.setdefault("log_channel_id", None)
            panel.setdefault("evaluation_channel_id", None)
            panel.setdefault("evaluation_title", "⭐ Avaliação recebida")
            panel.setdefault("evaluation_description", "Avalie o atendimento recebido.")
            panel.setdefault("evaluation_color", 0x5865F2)
            panel.setdefault("evaluation_thumbnail_url", "")
            panel.setdefault("staff_ticket_counts", {})
            panel.setdefault("categories", {})
        return panels or {"default": default_panel()}
    except (json.JSONDecodeError, OSError):
        return {"default": default_panel()}


def save_panels(panels):
    with open(PANELS_FILE, "w", encoding="utf-8") as file:
        json.dump(panels, file, ensure_ascii=False, indent=2)


PANELS = load_panels()


def panel_embed(panel_id: str = "default") -> discord.Embed:
    config = PANELS[panel_id]["panel"]
    embed = discord.Embed(
        title=config["title"],
        description=config["description"],
        color=config["color"]
    )
    if config["image_url"]:
        embed.set_image(url=config["image_url"])
    return embed


def ticket_embed(
    panel_id: str,
    category_name: str,
    member: discord.Member | None = None,
    responsible_role: discord.Role | None = None,
    assignee: discord.Member | None = None,
) -> discord.Embed:
    config = PANELS[panel_id]["ticket"]
    panel_name = PANELS[panel_id].get("name", "Painel")
    embed = discord.Embed(
        title=f"{category_name}",
        description=(
            f"Olá, {member.mention if member else 'usuário'}!\n\n"
            f"Descreva detalhadamente o motivo do seu contato e aguarde. "
            f"Nossa equipe irá analisar sua solicitação e atendê-lo assim que possível."
        ),
        color=PANELS[panel_id]["panel"]["color"]
    )
    embed.add_field(name="Aberto por", value=member.mention if member else "Usuário", inline=False)
    if responsible_role is not None:
        embed.add_field(name="Cargo responsável", value=responsible_role.mention, inline=False)
    else:
        embed.add_field(name="Cargo responsável", value="Não definido", inline=False)
    embed.add_field(
        name="Assumido por",
        value=assignee.mention if assignee is not None else "Ainda não assumido",
        inline=False
    )

    if config["image_url"]:
        embed.set_image(url=config["image_url"])
    return embed


def ticket_participant_ids(channel):
    topic = getattr(channel, "topic", "") or ""
    participant_ids = set(re.findall(r"Dono do ticket: (\d+)", topic))
    participant_ids.update(re.findall(r"Assumido por: (\d+)", topic))
    participants_match = re.search(r"Participantes: ([\d,]+)", topic)
    if participants_match:
        participant_ids.update(participants_match.group(1).split(","))
    return sorted(participant_ids)


def increment_staff_ticket_count(panel_id, staff_id):
    counts = PANELS[panel_id].setdefault("staff_ticket_counts", {})
    staff_key = str(staff_id)
    counts[staff_key] = counts.get(staff_key, 0) + 1
    save_panels(PANELS)
    return counts[staff_key]


async def send_ticket_log(guild, panel_id, title, description, color=0x5865F2, ticket_channel=None):
    channel_id = PANELS[panel_id].get("log_channel_id")
    if channel_id is None:
        return
    channel = bot.get_channel(channel_id)
    if not isinstance(channel, discord.TextChannel):
        return
    embed = discord.Embed(title=title, description=description, color=color)
    if ticket_channel is not None:
        participant_ids = ticket_participant_ids(ticket_channel)
        embed.add_field(
            name="IDs dos participantes",
            value=", ".join(participant_ids) if participant_ids else "Nenhum participante registrado",
            inline=False
        )
    embed.timestamp = discord.utils.utcnow()
    try:
        await channel.send(embed=embed)
    except discord.HTTPException:
        return


async def send_ticket_transcript(ticket_channel, panel_id, closed_by):
    channel_id = PANELS[panel_id].get("log_channel_id")
    if channel_id is None or ticket_channel.guild is None:
        return

    log_channel = bot.get_channel(channel_id)
    if not isinstance(log_channel, discord.TextChannel):
        return

    topic = getattr(ticket_channel, "topic", "") or ""
    owner_match = re.search(r"Dono do ticket: (\d+)", topic)
    category_match = re.search(r"Categoria: (.+?) \| Painel:", topic)
    assignee_match = re.search(r"Assumido por: (\d+)", topic)
    owner_id = int(owner_match.group(1)) if owner_match else None
    category_name = category_match.group(1) if category_match else "Não definida"
    assignee_id = int(assignee_match.group(1)) if assignee_match else None
    owner = ticket_channel.guild.get_member(owner_id) if owner_id else None
    assignee = ticket_channel.guild.get_member(assignee_id) if assignee_id else None
    transcript_lines = [
        f"TRANSCRIPT DO TICKET: {ticket_channel.name}",
        f"Servidor: {ticket_channel.guild.name}",
        f"Categoria: {category_name}",
        f"Aberto por: {owner or 'Usuário não encontrado'}",
        f"Assumido por: {assignee or 'Não assumido'}",
        f"Fechado por: {closed_by}",
        f"Criado em: {ticket_channel.created_at.strftime('%d/%m/%Y às %H:%M:%S')}",
        "",
        "MENSAGENS",
        "",
    ]
    message_count = 0
    async for message in ticket_channel.history(limit=None, oldest_first=True):
        timestamp = message.created_at.strftime("%d/%m/%Y às %H:%M:%S")
        author_name = getattr(message.author, "display_name", str(message.author))
        transcript_lines.extend((f"[{timestamp}] {author_name}", message.content or "Mensagem sem texto."))
        for embed in message.embeds:
            if embed.title:
                transcript_lines.append(f"Embed: {embed.title}")
            if embed.description:
                transcript_lines.append(embed.description)
            if embed.fields:
                transcript_lines.extend(f"{field.name}: {field.value}" for field in embed.fields)
        for attachment in message.attachments:
            transcript_lines.append(f"Anexo: {attachment.filename} ({attachment.url})")
        transcript_lines.append(f"Mensagem no Discord: {message.jump_url}")
        transcript_lines.extend(("", "─" * 72, ""))
        message_count += 1

    transcript_lines.insert(8, f"Mensagens: {message_count}")
    transcript = "\n".join(transcript_lines).encode("utf-8", errors="replace")
    if len(transcript) > 7_500_000:
        transcript = transcript[:7_500_000].decode("utf-8", errors="ignore").encode("utf-8")

    file = discord.File(io.BytesIO(transcript), filename="ticket-transcript.txt")
    try:
        transcript_message = await log_channel.send(
            content=f"Transcript do ticket **{ticket_channel.name}**",
            file=file
        )
    except discord.HTTPException:
        return

    attachment = transcript_message.attachments[0]
    download_view = discord.ui.View(timeout=None)
    download_view.add_item(
        discord.ui.Button(
            label="Baixar transcript",
            emoji="⬇️",
            style=discord.ButtonStyle.link,
            url=attachment.url
        )
    )
    await transcript_message.edit(view=download_view)


def panel_id_from_channel(channel):
    topic = getattr(channel, "topic", "") or ""
    panel_match = re.search(r"Painel: ([a-zA-Z0-9]+)", topic)
    panel_id = panel_match.group(1) if panel_match else "default"
    return panel_id if panel_id in PANELS else "default"


def ticket_assignee_from_channel(channel):
    topic = getattr(channel, "topic", "") or ""
    owner_match = re.search(r"Assumido por: (\d+)", topic)
    if owner_match:
        return int(owner_match.group(1))
    return None


async def is_ticket_admin(interaction: discord.Interaction) -> bool:
    member = interaction.user
    return (
        await bot.is_owner(member)
        or getattr(member, "guild_permissions", None).manage_channels
    )


async def defer_interaction(interaction: discord.Interaction, *, ephemeral: bool = True):
    if interaction.response.is_done():
        return

    try:
        await interaction.response.defer(ephemeral=ephemeral)
    except discord.HTTPException as error:
        if error.code != 40060:
            raise


class PanelConfigModal(discord.ui.Modal, title="Configurar painel"):
    def __init__(self, panel_id):
        super().__init__()
        self.panel_id = panel_id
        config = PANELS[panel_id]["panel"]
        self.panel_title.default = config["title"]
        self.panel_description.default = config["description"]
        self.panel_color.default = f"{config['color']:06X}"
        self.panel_image_url.default = config["image_url"]

    panel_title = discord.ui.TextInput(
        label="Título da embed",
        default="Central de atendimento",
        max_length=256
    )
    panel_description = discord.ui.TextInput(
        label="Descrição da embed",
        default="Clique no menu abaixo para abrir um ticket privado.",
        style=discord.TextStyle.paragraph,
        max_length=4000
    )
    panel_color = discord.ui.TextInput(
        label="Cor hexadecimal sem #",
        default="5865F2",
        min_length=6,
        max_length=6
    )
    panel_image_url = discord.ui.TextInput(
        label="URL da imagem ou GIF (opcional)",
        placeholder="https://exemplo.com/imagem.gif",
        required=False,
        max_length=1000
    )

    async def on_submit(self, interaction: discord.Interaction):
        color_text = str(self.panel_color.value).strip().lstrip("#")
        if not re.fullmatch(r"[0-9a-fA-F]{6}", color_text):
            await interaction.response.send_message(
                "A cor precisa ter 6 caracteres hexadecimais, por exemplo: 5865F2.",
                ephemeral=True
            )
            return

        image_url = str(self.panel_image_url.value).strip()
        if image_url and not image_url.startswith(("http://", "https://")):
            await interaction.response.send_message(
                "A imagem precisa ser um link começando com http:// ou https://.",
                ephemeral=True
            )
            return

        config = PANELS[self.panel_id]["panel"]
        config["title"] = str(self.panel_title.value)
        config["description"] = str(self.panel_description.value)
        config["color"] = int(color_text, 16)
        config["image_url"] = image_url
        save_panels(PANELS)
        await interaction.response.send_message(
            "Configuração salva. Use Publicar painel para enviar a nova embed.",
            ephemeral=True
        )


class TicketConfigModal(discord.ui.Modal, title="Configurar embed do ticket"):
    def __init__(self, panel_id):
        super().__init__()
        self.panel_id = panel_id
        config = PANELS[panel_id]["ticket"]
        self.ticket_title.default = config["title"]
        self.ticket_description.default = config["description"]
        self.ticket_image_url.default = config["image_url"]

    ticket_title = discord.ui.TextInput(
        label="Título da embed do ticket",
        default="Atendimento iniciado",
        max_length=256
    )
    ticket_description = discord.ui.TextInput(
        label="Descrição da embed do ticket",
        default="Explique aqui como podemos ajudar você.",
        style=discord.TextStyle.paragraph,
        max_length=4000
    )
    ticket_image_url = discord.ui.TextInput(
        label="URL da imagem ou GIF (opcional)",
        placeholder="https://exemplo.com/imagem.gif",
        required=False,
        max_length=1000
    )

    async def on_submit(self, interaction: discord.Interaction):
        image_url = str(self.ticket_image_url.value).strip()
        if image_url and not image_url.startswith(("http://", "https://")):
            await interaction.response.send_message(
                "A imagem precisa ser um link começando com http:// ou https://.",
                ephemeral=True
            )
            return

        config = PANELS[self.panel_id]["ticket"]
        config["title"] = str(self.ticket_title.value)
        config["description"] = str(self.ticket_description.value)
        config["image_url"] = image_url
        save_panels(PANELS)
        await interaction.response.send_message(
            "Embed dos tickets configurada.",
            ephemeral=True
        )


class TicketCategoryModal(discord.ui.Modal, title="Configurar categoria"):
    def __init__(self, panel_id, editing_name=None):
        super().__init__()
        self.panel_id = panel_id
        self.editing_name = editing_name
        if editing_name is not None:
            config = PANELS[panel_id]["categories"][editing_name]
            self.category_name.default = editing_name
            self.role_id.default = str(config.get("role_id") or "")
            self.category_description.default = config.get("description", "")
            self.channel_category_id.default = str(config.get("channel_category_id") or "")
            self.emoji_id.default = str(config.get("emoji_id") or "")

    category_name = discord.ui.TextInput(
        label="Nome da categoria",
        placeholder="Exemplo: Suporte",
        max_length=50
    )
    role_id = discord.ui.TextInput(
        label="ID do cargo responsável",
        placeholder="Exemplo: 123456789012345678",
        max_length=30
    )
    category_description = discord.ui.TextInput(
        label="Descrição da categoria",
        placeholder="Exemplo: Ajuda geral",
        required=False,
        max_length=100
    )
    channel_category_id = discord.ui.TextInput(
        label="ID da categoria do Discord",
        placeholder="Onde o ticket será criado",
        required=False,
        max_length=30
    )
    emoji_id = discord.ui.TextInput(
        label="ID do emoji personalizado",
        placeholder="Opcional: 123456789012345678",
        required=False,
        max_length=30
    )

    async def on_submit(self, interaction: discord.Interaction):
        name = str(self.category_name.value).strip()
        role_id_text = re.sub(r"\D", "", str(self.role_id.value))
        if not role_id_text or interaction.guild is None:
            await interaction.response.send_message(
                "Informe um ID de cargo válido dentro do servidor.",
                ephemeral=True
            )
            return

        role = interaction.guild.get_role(int(role_id_text))
        if role is None:
            await interaction.response.send_message(
                "Não encontrei esse cargo neste servidor.",
                ephemeral=True
            )
            return

        channel_category_id_text = re.sub(r"\D", "", str(self.channel_category_id.value))
        channel_category = None
        if channel_category_id_text:
            channel_category = interaction.guild.get_channel(int(channel_category_id_text))
            if not isinstance(channel_category, discord.CategoryChannel):
                await interaction.response.send_message(
                    "Não encontrei uma categoria do Discord com esse ID.",
                    ephemeral=True
                )
                return

        emoji_id_text = re.sub(r"\D", "", str(self.emoji_id.value))
        emoji = None
        if emoji_id_text:
            emoji = interaction.guild.get_emoji(int(emoji_id_text))
            if emoji is None:
                await interaction.response.send_message(
                    "Não encontrei esse emoji personalizado no servidor.",
                    ephemeral=True
                )
                return

        if self.editing_name is not None and self.editing_name != name:
            PANELS[self.panel_id]["categories"].pop(self.editing_name, None)

        PANELS[self.panel_id]["categories"][name] = {
            "role_id": role.id,
            "description": str(self.category_description.value).strip() or "Atendimento",
            "channel_category_id": channel_category.id if channel_category else None,
            "emoji_id": emoji.id if emoji else None
        }
        save_panels(PANELS)
        location = channel_category.name if channel_category else "Tickets (padrão)"
        emoji_text = str(emoji) if emoji else "sem emoji personalizado"
        await interaction.response.send_message(
            f"Categoria **{name}** configurada para {role.mention}, "
            f"criação em **{location}** e {emoji_text}.",
            ephemeral=True
        )


class CategoryEditSelect(discord.ui.Select):
    def __init__(self, panel_id):
        self.panel_id = panel_id
        options = [
            discord.SelectOption(label=name, value=name, description="Editar esta opção")
            for name in PANELS[panel_id]["categories"]
        ]
        super().__init__(placeholder="Escolha uma opção para editar...", options=options[:25])

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(
            TicketCategoryModal(self.panel_id, self.values[0])
        )


class CategoryRemoveSelect(discord.ui.Select):
    def __init__(self, panel_id):
        self.panel_id = panel_id
        options = [
            discord.SelectOption(label=name, value=name, description="Remover esta opção")
            for name in PANELS[panel_id]["categories"]
        ]
        super().__init__(placeholder="Escolha uma opção para remover...", options=options[:25])

    async def callback(self, interaction: discord.Interaction):
        category_name = self.values[0]
        categories = PANELS[self.panel_id]["categories"]
        if len(categories) == 1:
            await interaction.response.send_message(
                "O painel precisa manter pelo menos uma opção de atendimento.",
                ephemeral=True
            )
            return
        del categories[category_name]
        save_panels(PANELS)
        await interaction.response.send_message(
            f"A opção **{category_name}** foi removida e salva.",
            ephemeral=True
        )


class CategoryManagerView(discord.ui.View):
    def __init__(self, panel_id):
        super().__init__(timeout=180)
        self.panel_id = panel_id

    @discord.ui.button(label="Adicionar opção", style=discord.ButtonStyle.green, emoji="➕")
    async def add_category(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(TicketCategoryModal(self.panel_id))

    @discord.ui.button(label="Editar opção", style=discord.ButtonStyle.primary, emoji="✏️")
    async def edit_category(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(
            "Escolha a opção que deseja editar:",
            view=CategoryEditView(self.panel_id),
            ephemeral=True
        )

    @discord.ui.button(label="Remover opção", style=discord.ButtonStyle.red, emoji="🗑️")
    async def remove_category(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(
            "Escolha a opção que deseja remover:",
            view=CategoryRemoveView(self.panel_id),
            ephemeral=True
        )


class CategoryEditView(discord.ui.View):
    def __init__(self, panel_id):
        super().__init__(timeout=180)
        self.add_item(CategoryEditSelect(panel_id))


class CategoryRemoveView(discord.ui.View):
    def __init__(self, panel_id):
        super().__init__(timeout=180)
        self.add_item(CategoryRemoveSelect(panel_id))


class LogChannelModal(discord.ui.Modal, title="Configurar canal de logs"):
    guild_id = discord.ui.TextInput(
        label="ID do servidor de logs",
        placeholder="Deixe vazio para usar o servidor do ticket",
        required=False,
        max_length=30
    )
    channel_id = discord.ui.TextInput(
        label="ID do canal de registro",
        placeholder="Deixe vazio para desativar os logs",
        required=False,
        max_length=30
    )

    def __init__(self, panel_id):
        super().__init__()
        self.panel_id = panel_id
        current_guild_id = PANELS[panel_id].get("log_guild_id")
        current_id = PANELS[panel_id].get("log_channel_id")
        self.guild_id.default = str(current_guild_id or "")
        self.channel_id.default = str(current_id or "")

    async def on_submit(self, interaction: discord.Interaction):
        guild_id_text = re.sub(r"\D", "", str(self.guild_id.value))
        channel_id_text = re.sub(r"\D", "", str(self.channel_id.value))
        guild_id = interaction.guild.id if interaction.guild and not guild_id_text else None
        if guild_id_text:
            guild_id = int(guild_id_text)
        channel_id = None
        if channel_id_text:
            requested_channel_id = int(channel_id_text)
            channel = bot.get_channel(requested_channel_id)
            if channel is None and guild_id:
                target_guild = bot.get_guild(guild_id)
                if target_guild is not None:
                    channel = target_guild.get_channel(requested_channel_id)
            if channel is None:
                try:
                    channel = await bot.fetch_channel(requested_channel_id)
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    channel = None
            if not isinstance(channel, discord.TextChannel):
                await interaction.response.send_message(
                    "Não encontrei um canal de texto com esse ID. Confira se copiou o ID do canal e se o bot está nesse servidor.",
                    ephemeral=True
                )
                return
            channel_id = channel.id
            guild_id = channel.guild.id

        PANELS[self.panel_id]["log_guild_id"] = guild_id if channel_id else None
        PANELS[self.panel_id]["log_channel_id"] = channel_id
        save_panels(PANELS)
        await interaction.response.send_message(
            "Canal de logs salvo." if channel_id else "Logs desativados para este painel.",
            ephemeral=True
        )


class EvaluationConfigModal(discord.ui.Modal, title="Configurar avaliações"):
    channel_id = discord.ui.TextInput(
        label="ID do canal de avaliações",
        placeholder="Deixe vazio para desativar",
        required=False,
        max_length=30
    )
    title_input = discord.ui.TextInput(
        label="Título da embed",
        max_length=256
    )
    description_input = discord.ui.TextInput(
        label="Descrição da embed",
        style=discord.TextStyle.paragraph,
        max_length=4000
    )
    color_input = discord.ui.TextInput(
        label="Cor hexadecimal sem #",
        max_length=6
    )
    thumbnail_url = discord.ui.TextInput(
        label="URL do thumbnail",
        placeholder="https://exemplo.com/thumbnail.png",
        required=False,
        max_length=1000
    )

    def __init__(self, panel_id):
        super().__init__()
        self.panel_id = panel_id
        panel = PANELS[panel_id]
        self.channel_id.default = str(panel.get("evaluation_channel_id") or "")
        self.title_input.default = panel.get("evaluation_title", "⭐ Avaliação recebida")
        self.description_input.default = panel.get("evaluation_description", "Avalie o atendimento recebido.")
        self.color_input.default = f"{panel.get('evaluation_color', 0x5865F2):06X}"
        self.thumbnail_url.default = panel.get("evaluation_thumbnail_url", "")

    async def on_submit(self, interaction: discord.Interaction):
        channel_id_text = re.sub(r"\D", "", str(self.channel_id.value))
        channel = None
        if channel_id_text:
            channel = bot.get_channel(int(channel_id_text))
            if channel is None:
                try:
                    channel = await bot.fetch_channel(int(channel_id_text))
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    channel = None
            if not isinstance(channel, discord.TextChannel):
                await interaction.response.send_message("Não encontrei um canal de texto válido para as avaliações.", ephemeral=True)
                return

        color_text = str(self.color_input.value).strip().lstrip("#")
        thumbnail_url = str(self.thumbnail_url.value).strip()
        if not re.fullmatch(r"[0-9a-fA-F]{6}", color_text):
            await interaction.response.send_message("A cor precisa ter 6 caracteres hexadecimais.", ephemeral=True)
            return
        if thumbnail_url and not thumbnail_url.startswith(("http://", "https://")):
            await interaction.response.send_message("O thumbnail precisa ser um link começando com http:// ou https://.", ephemeral=True)
            return

        panel = PANELS[self.panel_id]
        panel["evaluation_channel_id"] = channel.id if channel else None
        panel["evaluation_title"] = str(self.title_input.value).strip() or "⭐ Avaliação recebida"
        panel["evaluation_description"] = str(self.description_input.value).strip() or "Avalie o atendimento recebido."
        panel["evaluation_color"] = int(color_text, 16)
        panel["evaluation_thumbnail_url"] = thumbnail_url
        save_panels(PANELS)
        await interaction.response.send_message(
            "Configuração das avaliações salva." if channel else "Avaliações desativadas para este painel.",
            ephemeral=True
        )


def panel_manager_embed(panel_id):
    panel = PANELS[panel_id]
    log_status = "configurado" if panel.get("log_channel_id") else "não configurado"
    embed = discord.Embed(
        title=f"⚙️ Editando painel: {panel['name']}",
        description="Selecione uma ação abaixo para editar este painel.",
        color=panel["panel"]["color"]
    )
    embed.add_field(name="📝 Embed do painel", value=panel["panel"]["title"], inline=False)
    embed.add_field(name="🎫 Embed dos tickets", value=panel["ticket"]["title"], inline=False)
    embed.add_field(name="📚 Categorias", value=str(len(panel["categories"])), inline=True)
    embed.add_field(name="📋 Canal de logs", value=log_status, inline=True)
    if panel["panel"]["image_url"]:
        embed.set_thumbnail(url=panel["panel"]["image_url"])
    return embed


def staff_stats_embed(guild):
    total_counts = {}
    for panel in PANELS.values():
        for staff_id, count in panel.get("staff_ticket_counts", {}).items():
            total_counts[staff_id] = total_counts.get(staff_id, 0) + count

    embed = discord.Embed(
        title="📊 Tickets atendidos por staff",
        description="Contagem de tickets assumidos, considerando todos os painéis.",
        color=0x5865F2
    )
    if not total_counts:
        embed.description = "Ainda não há tickets assumidos por nenhum staff."
        return embed

    lines = []
    for staff_id, count in sorted(total_counts.items(), key=lambda item: item[1], reverse=True):
        member = guild.get_member(int(staff_id)) if guild is not None else None
        name = member.mention if member is not None else f"Usuário desconhecido (<@{staff_id}>)"
        lines.append(f"{name} (`{staff_id}`): **{count}** ticket(s)")
    embed.add_field(name="Ranking de atendimento", value="\n".join(lines[:25]), inline=False)
    return embed


class PanelManagerView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=180)
        for index, (panel_id, panel) in enumerate(list(PANELS.items())[:24]):
            self.add_item(PanelButton(panel_id, panel["name"], index // 5))
        self.add_item(CreatePanelButton())


class PanelButton(discord.ui.Button):
    def __init__(self, panel_id, panel_name, row):
        super().__init__(
            label=panel_name[:80],
            style=discord.ButtonStyle.secondary,
            emoji="🎫",
            row=row
        )
        self.panel_id = panel_id

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_message(
            embed=panel_manager_embed(self.panel_id),
            view=PanelEditorView(self.panel_id),
            ephemeral=True
        )


class CreatePanelButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Criar novo painel", style=discord.ButtonStyle.success, emoji="➕", row=4)

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(CreatePanelModal())


class CreatePanelModal(discord.ui.Modal, title="Criar novo painel"):
    panel_name = discord.ui.TextInput(
        label="Nome do painel",
        placeholder="Exemplo: Ticket Compra/Venda",
        max_length=80
    )

    async def on_submit(self, interaction: discord.Interaction):
        panel_id = uuid.uuid4().hex[:12]
        panel = default_panel()
        panel["name"] = str(self.panel_name.value).strip() or "Novo painel"
        PANELS[panel_id] = panel
        save_panels(PANELS)
        await interaction.response.send_message(
            f"Painel **{panel['name']}** criado e salvo. Selecione-o no gerenciador para editar.",
            ephemeral=True
        )


class PanelEditorView(discord.ui.View):
    def __init__(self, panel_id):
        super().__init__(timeout=180)
        buttons = [
            ("Título / descrição", "panel_embed", discord.ButtonStyle.primary, "✏️"),
            ("Embed dos tickets", "ticket_embed", discord.ButtonStyle.primary, "🎫"),
            ("Categorias", "category", discord.ButtonStyle.secondary, "👥"),
            ("Canal de logs", "logs", discord.ButtonStyle.secondary, "📋"),
            ("Avaliações", "evaluations", discord.ButtonStyle.secondary, "⭐"),
            ("Estatísticas dos staffs", "stats", discord.ButtonStyle.secondary, "📊"),
            ("Publicar painel", "publish", discord.ButtonStyle.success, "📨")
        ]
        for label, action, style, emoji in buttons:
            self.add_item(PanelActionButton(panel_id, label, action, style, emoji))


class PanelActionButton(discord.ui.Button):
    def __init__(self, panel_id, label, action, style, emoji):
        super().__init__(label=label, style=style, emoji=emoji)
        self.panel_id = panel_id
        self.action = action

    async def callback(self, interaction: discord.Interaction):
        if self.action == "panel_embed":
            await interaction.response.send_modal(PanelConfigModal(self.panel_id))
        elif self.action == "ticket_embed":
            await interaction.response.send_modal(TicketConfigModal(self.panel_id))
        elif self.action == "category":
            await interaction.response.send_message(
                "Gerencie as opções que aparecem no menu dos tickets:",
                view=CategoryManagerView(self.panel_id),
                ephemeral=True
            )
        elif self.action == "logs":
            await interaction.response.send_modal(LogChannelModal(self.panel_id))
        elif self.action == "evaluations":
            await interaction.response.send_modal(EvaluationConfigModal(self.panel_id))
        elif self.action == "stats":
            if not await is_ticket_admin(interaction):
                await interaction.response.send_message(
                    "Você não tem permissão para visualizar as estatísticas.",
                    ephemeral=True
                )
                return
            await interaction.response.send_message(
                embed=staff_stats_embed(interaction.guild),
                ephemeral=True
            )
        else:
            await defer_interaction(interaction)
            await interaction.channel.send(
                embed=panel_embed(self.panel_id),
                view=TicketView(self.panel_id)
            )
            await interaction.edit_original_response(content="Painel publicado.")


class RenameTicketModal(discord.ui.Modal, title="Renomear ticket"):
    channel_name = discord.ui.TextInput(
        label="Novo nome do canal",
        placeholder="exemplo: suporte-joao",
        max_length=90
    )

    async def on_submit(self, interaction: discord.Interaction):
        new_name = re.sub(r"[^a-zA-Z0-9-]", "-", str(self.channel_name.value).lower())
        new_name = re.sub(r"-{2,}", "-", new_name).strip("-")
        if not new_name:
            await interaction.response.send_message(
                "Digite um nome válido para o canal.",
                ephemeral=True
            )
            return

        if not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message(
                "Este comando só funciona em um canal de texto.",
                ephemeral=True
            )
            return

        await interaction.channel.edit(name=new_name)
        panel_id = panel_id_from_channel(interaction.channel)
        await send_ticket_log(
            interaction.guild,
            panel_id,
            "Ticket renomeado",
            f"{interaction.user.mention} renomeou o canal para **{new_name}**.",
            ticket_channel=interaction.channel
        )
        await interaction.response.send_message(
            f"O ticket agora se chama **{new_name}**.",
            ephemeral=True
        )


class AddMemberModal(discord.ui.Modal, title="Adicionar membro ao ticket"):
    member_value = discord.ui.TextInput(
        label="ID ou menção do membro",
        placeholder="Exemplo: 123456789012345678",
        max_length=30
    )

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.guild is None or not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message(
                "Este botão só funciona dentro de um ticket do servidor.",
                ephemeral=True
            )
            return

        member_id_text = re.sub(r"\D", "", str(self.member_value.value))
        if not member_id_text:
            await interaction.response.send_message(
                "Digite o ID ou mencione um membro válido.",
                ephemeral=True
            )
            return

        member = interaction.guild.get_member(int(member_id_text))
        if member is None:
            try:
                member = await interaction.guild.fetch_member(int(member_id_text))
            except discord.NotFound:
                await interaction.response.send_message(
                    "Não encontrei esse membro no servidor.",
                    ephemeral=True
                )
                return

        await interaction.channel.set_permissions(
            member,
            view_channel=True,
            send_messages=True,
            read_message_history=True
        )
        topic = getattr(interaction.channel, "topic", "") or ""
        participant_ids = ticket_participant_ids(interaction.channel)
        if str(member.id) not in participant_ids:
            participant_ids.append(str(member.id))
        topic = re.sub(r"\| Participantes: [\d,]+", "", topic).strip()
        topic = topic + f" | Participantes: {','.join(sorted(set(participant_ids)))}"
        await interaction.channel.edit(topic=topic)
        panel_id = panel_id_from_channel(interaction.channel)
        await send_ticket_log(
            interaction.guild,
            panel_id,
            "Membro adicionado ao ticket",
            f"{interaction.user.mention} adicionou {member.mention} ao ticket.",
            ticket_channel=interaction.channel
        )
        await interaction.response.send_message(
            f"{member.mention} foi adicionado ao ticket.",
            ephemeral=False
        )


class TicketAdminSelect(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(label="Notificar usuário", value="notify", emoji="🔔"),
            discord.SelectOption(label="Renomear ticket", value="rename", emoji="✏️"),
            discord.SelectOption(label="Adicionar membro", value="add_member", emoji="👤")
        ]
        super().__init__(
            placeholder="Ações administrativas do ticket...",
            options=options,
            custom_id="ticket:admin_actions",
            row=1
        )

    async def callback(self, interaction: discord.Interaction):
        if not await is_ticket_admin(interaction):
            await interaction.response.send_message(
                "Você não tem permissão para administrar este ticket.",
                ephemeral=True
            )
            return

        if interaction.guild is None or not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message(
                "Esta ação só funciona dentro de um ticket do servidor.",
                ephemeral=True
            )
            return

        if self.values[0] == "notify":
            topic = getattr(interaction.channel, "topic", "") or ""
            owner_match = re.search(r"Dono do ticket: (\d+)", topic)
            if owner_match is None:
                await interaction.response.send_message(
                    "Não foi possível localizar o dono do ticket.",
                    ephemeral=True
                )
                return

            try:
                owner = await interaction.guild.fetch_member(int(owner_match.group(1)))
            except discord.NotFound:
                await interaction.response.send_message(
                    "O usuário dono deste ticket não está mais no servidor.",
                    ephemeral=True
                )
                return

            try:
                await owner.send(
                    f"{interaction.user.mention} notificou você sobre o ticket {interaction.channel.mention} "
                    f"em {interaction.guild.name}."
                )
            except discord.Forbidden:
                await interaction.response.send_message(
                    "Não foi possível enviar a notificação: o usuário está com mensagens diretas bloqueadas.",
                    ephemeral=True
                )
                return

            await interaction.response.send_message(
                "Notificação enviada ao usuário do ticket.",
                ephemeral=True
            )
        elif self.values[0] == "rename":
            await interaction.response.send_modal(RenameTicketModal())
        else:
            await interaction.response.send_modal(AddMemberModal())


class TicketView(discord.ui.View):
    def __init__(self, panel_id="default"):
        super().__init__(timeout=None)
        self.add_item(TicketCategorySelect(panel_id))


class TicketActionButton(discord.ui.Button):
    def __init__(self, label: str, style: discord.ButtonStyle, emoji: str, callback_name: str, owner_id: int | None = None):
        super().__init__(label=label, style=style, emoji=emoji, custom_id=f"ticket_action:{callback_name}:{owner_id or 0}")
        self.callback_name = callback_name
        self.owner_id = owner_id

    async def callback(self, interaction: discord.Interaction):
        if self.callback_name == "assumir":
            if interaction.guild is None or interaction.channel is None:
                await interaction.response.send_message(
                    "Este botão só funciona em um servidor.",
                    ephemeral=True
                )
                return

            current_assignee = ticket_assignee_from_channel(interaction.channel)
            if current_assignee is not None:
                if current_assignee == interaction.user.id:
                    await interaction.response.send_message(
                        "Você já assumiu este ticket.",
                        ephemeral=True
                    )
                    return

                assignee_member = interaction.guild.get_member(current_assignee)
                assignee_display = assignee_member.mention if assignee_member is not None else f"<@{current_assignee}>"
                await interaction.response.send_message(
                    f"Este ticket já foi assumido por {assignee_display}.",
                    ephemeral=True
                )
                return

            await defer_interaction(interaction)
            panel_id = panel_id_from_channel(interaction.channel)
            category_name = None
            category = PANELS[panel_id].get("categories", {})
            for name, data in category.items():
                if interaction.channel.name.startswith(re.sub(r"[^a-zA-Z0-9-]", "-", name.lower())):
                    category_name = name
                    break
            if category_name is None:
                topic = getattr(interaction.channel, "topic", "") or ""
                category_match = re.search(r"Categoria: (.+?) \| Painel:", topic)
                category_name = category_match.group(1) if category_match else "Suporte"

            role_id = None
            for name, data in PANELS[panel_id].get("categories", {}).items():
                if category_name == name:
                    role_id = data.get("role_id")
                    break

            responsible_role = None
            if role_id is not None:
                responsible_role = interaction.guild.get_role(role_id)

            topic = getattr(interaction.channel, "topic", "") or ""
            topic = re.sub(r"\| Assumido por: \d+", "", topic).strip()
            topic = topic + f" | Assumido por: {interaction.user.id}"
            await interaction.channel.edit(topic=topic)
            staff_name = re.sub(r"[^a-zA-Z0-9-]", "-", interaction.user.display_name.lower()).strip("-")
            staff_name = staff_name[:70] or str(interaction.user.id)
            await interaction.channel.edit(name=f"atendido-{staff_name}")

            if responsible_role is not None:
                await interaction.channel.set_permissions(
                    responsible_role,
                    view_channel=True,
                    send_messages=False,
                    read_message_history=True
                )
            await interaction.channel.set_permissions(
                interaction.user,
                view_channel=True,
                send_messages=True,
                read_message_history=True
            )
            tickets_handled = increment_staff_ticket_count(panel_id, interaction.user.id)

            if interaction.message is not None:
                if interaction.message.embeds:
                    updated_embed = interaction.message.embeds[0].copy()
                    assignee_field_index = next(
                        (
                            index for index, field in enumerate(updated_embed.fields)
                            if field.name == "Assumido por"
                        ),
                        None
                    )
                    if assignee_field_index is None:
                        updated_embed.add_field(
                            name="Assumido por",
                            value=interaction.user.mention,
                            inline=False
                        )
                    else:
                        updated_embed.set_field_at(
                            assignee_field_index,
                            name="Assumido por",
                            value=interaction.user.mention,
                            inline=updated_embed.fields[assignee_field_index].inline
                        )
                    await interaction.message.edit(embed=updated_embed)

            await interaction.edit_original_response(
                content=f"Ticket assumido por {interaction.user.mention}."
            )
            await send_ticket_log(
                interaction.guild,
                panel_id,
                "Ticket assumido",
                f"{interaction.user.mention} assumiu o ticket {interaction.channel.mention}.\n"
                f"Tickets atendidos por este staff: **{tickets_handled}**.",
                ticket_channel=interaction.channel
            )
            return

        if self.callback_name == "notify":
            if not await is_ticket_admin(interaction):
                await interaction.response.send_message(
                    "Somente administradores podem notificar o usuário do ticket.",
                    ephemeral=True
                )
                return

            if interaction.guild is None or interaction.channel is None:
                await interaction.response.send_message(
                    "Este botão só funciona em um servidor.",
                    ephemeral=True
                )
                return

            owner_id = self.owner_id
            if owner_id is None:
                topic = getattr(interaction.channel, "topic", "") or ""
                owner_match = re.search(r"Dono do ticket: (\d+)", topic)
                if owner_match:
                    owner_id = int(owner_match.group(1))

            if owner_id is None:
                await interaction.response.send_message(
                    "Não foi possível localizar o dono do ticket.",
                    ephemeral=True
                )
                return

            try:
                owner = await interaction.guild.fetch_member(owner_id)
            except discord.NotFound:
                await interaction.response.send_message(
                    "O usuário dono deste ticket não está mais no servidor.",
                    ephemeral=True
                )
                return

            try:
                await owner.send(
                    f"{interaction.user.mention} notificou você sobre o ticket {interaction.channel.mention} "
                    f"em {interaction.guild.name}."
                )
            except discord.Forbidden:
                await interaction.response.send_message(
                    "Não foi possível enviar a notificação: o usuário está com mensagens diretas bloqueadas.",
                    ephemeral=True
                )
                return

            await interaction.response.send_message(
                "Notificação enviada ao usuário do ticket.",
                ephemeral=True
            )
            return

        await close_ticket(interaction, self.owner_id)


class TicketCategorySelect(discord.ui.Select):
    def __init__(self, panel_id="default"):
        self.panel_id = panel_id
        categories = PANELS[panel_id]["categories"]
        options = [
            discord.SelectOption(
                label=name,
                value=name,
                description=data["description"][:100],
                emoji=(
                    discord.PartialEmoji(name="ticket", id=data["emoji_id"])
                    if data.get("emoji_id") else "🎫"
                )
            )
            for name, data in categories.items()
        ]
        super().__init__(
            placeholder="Escolha o tipo de atendimento...",
            options=options,
            custom_id=f"ticket:category:{panel_id}"
        )

    async def callback(self, interaction: discord.Interaction):
        category_name = self.values[0]
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message(
                "Este botão só funciona dentro de um servidor.",
                ephemeral=True
            )
            return

        categories = PANELS.get(self.panel_id, {}).get("categories", {})
        category_config = categories.get(category_name)
        if category_config is None:
            await interaction.response.send_message(
                "Esta opção de atendimento não está mais disponível. "
                "Peça à equipe para publicar o painel atualizado.",
                ephemeral=True
            )
            return

        await defer_interaction(interaction)

        safe_category_name = re.sub(r"[^a-zA-Z0-9-]", "-", category_name.lower())
        channel_name = f"{safe_category_name}-{interaction.user.id}"
        lock_key = (guild.id, interaction.user.id, self.panel_id, category_name)
        ticket_lock = TICKET_CREATION_LOCKS.setdefault(lock_key, asyncio.Lock())

        async with ticket_lock:
            existing_channel = None
            for channel in guild.text_channels:
                topic = getattr(channel, "topic", "") or ""
                owner_match = re.search(r"Dono do ticket: (\d+)", topic)
                category_match = re.search(r"Categoria: (.+?) \| Painel:", topic)
                panel_match = re.search(r"Painel: ([a-zA-Z0-9]+)", topic)
                if (
                    owner_match
                    and int(owner_match.group(1)) == interaction.user.id
                    and category_match
                    and category_match.group(1) == category_name
                    and panel_match
                    and panel_match.group(1) == self.panel_id
                ):
                    existing_channel = channel
                    break

            if existing_channel is not None:
                await interaction.edit_original_response(
                    content=f"Você já possui um ticket aberto: {existing_channel.mention}"
                )
                return

            category = None
            channel_category_id = category_config.get("channel_category_id")
            if channel_category_id is not None:
                category = guild.get_channel(channel_category_id)
            if not isinstance(category, discord.CategoryChannel):
                category = discord.utils.get(guild.categories, name="Tickets")
            if category is None:
                category = await guild.create_category("Tickets")

            permissions = {
                guild.default_role: discord.PermissionOverwrite(view_channel=False),
                interaction.user: discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True
                ),
                guild.me: discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                    manage_channels=True
                )
            }
            role_id = category_config["role_id"]
            responsible_role = None
            if role_id is not None:
                responsible_role = guild.get_role(role_id)
                if responsible_role is not None:
                    permissions[responsible_role] = discord.PermissionOverwrite(
                        view_channel=True,
                        send_messages=True,
                        read_message_history=True
                    )

            ticket_channel = await guild.create_text_channel(
                channel_name,
                category=category,
                overwrites=permissions,
                topic=(
                    f"Dono do ticket: {interaction.user.id} | "
                    f"Categoria: {category_name} | Painel: {self.panel_id} | "
                    f"Participantes: {interaction.user.id} | "
                    f"Cargo responsável: {role_id if role_id is not None else 'nenhum'}"
                )
            )

        await ticket_channel.send(
            content=f"Olá, {interaction.user.mention}!",
            embed=ticket_embed(
                self.panel_id,
                category_name,
                interaction.user,
                responsible_role,
                None
            ),
            view=CloseTicketView(interaction.user.id, responsible_role)
        )
        await send_ticket_log(
            guild,
            self.panel_id,
            "Ticket criado",
            f"{interaction.user.mention} abriu o ticket {ticket_channel.mention}.\n"
            f"Categoria: **{category_name}**",
            ticket_channel=ticket_channel
        )
        await interaction.edit_original_response(
            content=f"Seu ticket foi criado: {ticket_channel.mention}"
        )


class EvaluationCommentModal(discord.ui.Modal, title="Avaliar atendimento"):
    comment = discord.ui.TextInput(
        label="Comentário (opcional)",
        placeholder="Conte como foi seu atendimento...",
        style=discord.TextStyle.paragraph,
        required=False,
        max_length=1000
    )

    def __init__(self, panel_id, rating, ticket_name, staff_id):
        super().__init__()
        self.panel_id = panel_id
        self.rating = rating
        self.ticket_name = ticket_name
        self.staff_id = staff_id

    async def on_submit(self, interaction: discord.Interaction):
        panel = PANELS.get(self.panel_id)
        channel_id = panel.get("evaluation_channel_id") if panel else None
        channel = bot.get_channel(channel_id) if channel_id else None
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message("O canal de avaliações não está configurado.", ephemeral=True)
            return

        stars = "⭐" * self.rating
        description = panel.get("evaluation_description", "Avaliação recebida.")
        embed = discord.Embed(
            title=panel.get("evaluation_title", "⭐ Avaliação recebida"),
            description=description,
            color=panel.get("evaluation_color", 0x5865F2)
        )
        embed.add_field(name="Nota", value=f"{stars}  {self.rating}/5", inline=False)
        embed.add_field(name="Usuário", value=interaction.user.mention, inline=True)
        embed.add_field(name="Atendente", value=f"<@{self.staff_id}>" if self.staff_id else "Não identificado", inline=True)
        embed.add_field(name="Comentário", value=str(self.comment.value).strip() or "Sem comentário.", inline=False)
        embed.set_footer(text=f"{self.panel_id} • {self.ticket_name}")
        thumbnail_url = panel.get("evaluation_thumbnail_url", "")
        if thumbnail_url:
            embed.set_thumbnail(url=thumbnail_url)
        await channel.send(embed=embed)
        await interaction.response.send_message("Obrigado! Sua avaliação foi enviada.", ephemeral=True)


class EvaluationRatingButton(discord.ui.Button):
    def __init__(self, panel_id, rating, ticket_name, staff_id):
        super().__init__(label=f"{rating}/5", style=discord.ButtonStyle.primary, emoji="⭐")
        self.panel_id = panel_id
        self.rating = rating
        self.ticket_name = ticket_name
        self.staff_id = staff_id

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(
            EvaluationCommentModal(self.panel_id, self.rating, self.ticket_name, self.staff_id)
        )


class EvaluationView(discord.ui.View):
    def __init__(self, panel_id, ticket_name, staff_id):
        super().__init__(timeout=86400)
        for rating in range(1, 6):
            self.add_item(EvaluationRatingButton(panel_id, rating, ticket_name, staff_id))


async def send_evaluation_request(guild, owner_id, panel_id, ticket_name, staff_id):
    panel = PANELS.get(panel_id)
    if not panel or not panel.get("evaluation_channel_id"):
        return
    owner = guild.get_member(owner_id) if guild else None
    if owner is None and guild:
        try:
            owner = await guild.fetch_member(owner_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            return
    if owner is None:
        return
    embed = discord.Embed(
        title="⭐ Avalie seu atendimento",
        description="Seu ticket foi encerrado. Escolha uma nota de 1 a 5 estrelas e deixe um comentário, se quiser.",
        color=panel.get("evaluation_color", 0x5865F2)
    )
    thumbnail_url = panel.get("evaluation_thumbnail_url", "")
    if thumbnail_url:
        embed.set_thumbnail(url=thumbnail_url)
    try:
        await owner.send(embed=embed, view=EvaluationView(panel_id, ticket_name, staff_id))
    except (discord.Forbidden, discord.HTTPException):
        return


async def close_ticket(interaction: discord.Interaction, owner_id: int | None = None):
    channel = interaction.channel
    topic = getattr(channel, "topic", "") or ""
    owner_match = re.search(r"Dono do ticket: (\d+)", topic)
    ticket_owner_id = int(owner_match.group(1)) if owner_match else owner_id
    assignee_id = ticket_assignee_from_channel(channel)

    if interaction.user.id != assignee_id and not await bot.is_owner(interaction.user):
        await interaction.response.send_message(
            "Somente o staff que assumiu o ticket ou o dono do bot pode fechá-lo.",
            ephemeral=True
        )
        return

    await interaction.response.send_message(
        "Este ticket será fechado.",
        ephemeral=True
    )
    panel_id = panel_id_from_channel(channel)
    ticket_name = channel.name
    staff_id = assignee_id
    await send_evaluation_request(
        interaction.guild,
        ticket_owner_id,
        panel_id,
        ticket_name,
        staff_id
    )
    await send_ticket_transcript(
        channel,
        panel_id,
        interaction.user
    )
    await send_ticket_log(
        interaction.guild,
        panel_id,
        "Ticket fechado",
        f"{interaction.user.mention} fechou o ticket **{channel.name}**.",
        ticket_channel=channel
    )
    await channel.delete()


class CloseTicketView(discord.ui.View):
    def __init__(self, owner_id: int | None = None, responsible_role: discord.Role | None = None):
        super().__init__(timeout=None)
        self.owner_id = owner_id
        self.responsible_role = responsible_role
        self.add_item(TicketActionButton("Assumir Ticket", discord.ButtonStyle.primary, "🛠️", "assumir", owner_id))
        self.add_item(TicketActionButton("Fechar Ticket", discord.ButtonStyle.danger, "🔒", "close", owner_id))
        self.add_item(TicketAdminSelect())
