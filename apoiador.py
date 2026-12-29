"""Sistema de apoiadores por server tag com agradecimento e remoção automática."""

import asyncio
import json
import os
import re
import time

import discord
from discord import app_commands


CONFIG_FILE = "apoiadores.json"
_ANNOUNCED_CACHE: dict[tuple[int, int], float] = {}
_LOCKS: dict[int, asyncio.Lock] = {}


def get_member_lock(member_id: int) -> asyncio.Lock:
    if member_id not in _LOCKS:
        _LOCKS[member_id] = asyncio.Lock()
    return _LOCKS[member_id]


def default_guild_config() -> dict:
    return {
        "tag": "",
        "role_id": None,
        "channel_id": None,
        "color": "FF334B",
        "title": "👑 {guild}\n✨ Nova pessoa representando a comunidade!",
        "description": (
            "Que momento especial: {member} agora está usando a tag **{tag}** no perfil!\n\n"
            "Obrigado por levar o nome da comunidade com você. O cargo de reconhecimento já foi entregue automaticamente."
        ),
        "thumbnail_url": "",
        "footer_text": "{guild} • Obrigado por representar!",
    }


def load_configs() -> dict:
    if not os.path.exists(CONFIG_FILE):
        return {}
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)
            for guild_id, cfg in data.items():
                defaults = default_guild_config()
                for key, val in defaults.items():
                    cfg.setdefault(key, val)
            return data
    except (json.JSONDecodeError, OSError):
        return {}


def save_configs(configs: dict):
    with open(CONFIG_FILE, "w", encoding="utf-8") as file:
        json.dump(configs, file, ensure_ascii=False, indent=2)


CONFIGS = load_configs()


def get_guild_config(guild_id: int | str) -> dict:
    key = str(guild_id)
    if key not in CONFIGS:
        CONFIGS[key] = default_guild_config()
        save_configs(CONFIGS)
    return CONFIGS[key]


def member_has_configured_tag(member: discord.Member, config: dict) -> bool:
    primary_guild = getattr(member, "primary_guild", None)
    if primary_guild is None or not getattr(primary_guild, "identity_enabled", False):
        return False
    configured_tag = str(config.get("tag", "")).strip()
    return (
        primary_guild.id == member.guild.id
        and bool(configured_tag)
        and primary_guild.tag == configured_tag
    )


def build_supporter_embed(
    member: discord.Member, config: dict, role: discord.Role | None = None
) -> tuple[str, discord.Embed]:
    guild = member.guild
    tag = config.get("tag", "").strip() or "TAG"
    role_mention = role.mention if role else "@Apoiador"
    member_mention = member.mention
    member_id = str(member.id)
    guild_name = guild.name if guild else "Servidor"

    def replace_vars(text: str) -> str:
        return (
            text.replace("{member}", member_mention)
            .replace("{member_name}", member.display_name)
            .replace("{member_id}", member_id)
            .replace("{tag}", tag)
            .replace("{role}", role_mention)
            .replace("{guild}", guild_name)
        )

    raw_title = config.get("title") or default_guild_config()["title"]
    raw_desc = config.get("description") or default_guild_config()["description"]
    raw_footer = config.get("footer_text") or default_guild_config()["footer_text"]

    title = replace_vars(raw_title)
    description = replace_vars(raw_desc)
    footer_text = replace_vars(raw_footer)

    color_val = config.get("color", "FF334B")
    if isinstance(color_val, str):
        cleaned = color_val.lstrip("#")
        try:
            color_int = int(cleaned, 16)
        except ValueError:
            color_int = 0xFF334B
    elif isinstance(color_val, int):
        color_int = color_val
    else:
        color_int = 0xFF334B

    embed = discord.Embed(
        title=title,
        description=description,
        color=color_int,
        timestamp=discord.utils.utcnow(),
    )

    embed.add_field(
        name="Membro",
        value=f"{member_mention}\n{member_id}",
        inline=True,
    )
    embed.add_field(
        name="Tag em destaque",
        value=tag,
        inline=True,
    )
    embed.add_field(
        name="Reconhecimento",
        value=role_mention,
        inline=True,
    )

    thumbnail_url = str(config.get("thumbnail_url", "")).strip()
    if thumbnail_url and thumbnail_url.startswith(("http://", "https://")):
        embed.set_thumbnail(url=thumbnail_url)
    elif guild and guild.icon:
        embed.set_thumbnail(url=guild.icon.url)

    if guild and guild.icon:
        embed.set_footer(text=footer_text, icon_url=guild.icon.url)
    else:
        embed.set_footer(text=footer_text)

    content = member_mention
    return content, embed


async def send_supporter_announcement(
    member: discord.Member, config: dict, role: discord.Role | None = None
):
    channel_id = config.get("channel_id")
    if not channel_id or member.guild is None:
        return

    # Bloqueia envios duplicados para o mesmo membro no mesmo servidor (cooldown de 60s)
    cache_key = (member.guild.id, member.id)
    now = time.monotonic()
    last_time = _ANNOUNCED_CACHE.get(cache_key, 0)
    if now - last_time < 60:
        return
    _ANNOUNCED_CACHE[cache_key] = now

    channel = member.guild.get_channel(int(channel_id))
    if channel is None:
        try:
            channel = await member.guild.fetch_channel(int(channel_id))
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            return

    if not isinstance(channel, discord.TextChannel):
        return

    content, embed = build_supporter_embed(member, config, role)
    try:
        await channel.send(content=content, embed=embed)
    except (discord.Forbidden, discord.HTTPException):
        pass


async def apply_supporter_logic(member: discord.Member, config: dict | None = None) -> bool:
    if member.bot or member.guild is None:
        return False

    if config is None:
        config = CONFIGS.get(str(member.guild.id))
    if not config:
        return False

    role_id = config.get("role_id")
    if not role_id:
        return False

    role = member.guild.get_role(int(role_id))
    if role is None:
        return False

    has_tag = member_has_configured_tag(member, config)
    has_role = role in member.roles

    if has_tag and not has_role:
        if not role.is_assignable():
            return False
        try:
            await member.add_roles(role, reason="Membro adicionou a server tag configurada")
        except (discord.Forbidden, discord.HTTPException):
            return False

        await send_supporter_announcement(member, config, role)
        return True

    elif not has_tag and has_role:
        if not role.is_assignable():
            return False
        try:
            await member.remove_roles(role, reason="Membro removeu a server tag configurada")
        except (discord.Forbidden, discord.HTTPException):
            return False
        return True

    return False


class SupporterTextModal(discord.ui.Modal, title="Editar Textos do Agradecimento"):
    def __init__(self, guild_id: int):
        super().__init__()
        self.guild_id = guild_id
        config = get_guild_config(guild_id)

        self.title_input.default = config.get("title", default_guild_config()["title"])
        self.description_input.default = config.get("description", default_guild_config()["description"])
        self.footer_input.default = config.get("footer_text", default_guild_config()["footer_text"])

    title_input = discord.ui.TextInput(
        label="Título da Embed",
        style=discord.TextStyle.paragraph,
        max_length=256,
        required=True,
    )
    description_input = discord.ui.TextInput(
        label="Descrição da Embed",
        style=discord.TextStyle.paragraph,
        max_length=2000,
        required=True,
    )
    footer_input = discord.ui.TextInput(
        label="Texto do Rodapé",
        style=discord.TextStyle.short,
        max_length=200,
        required=True,
    )

    async def on_submit(self, interaction: discord.Interaction):
        config = get_guild_config(self.guild_id)
        config["title"] = str(self.title_input.value).strip()
        config["description"] = str(self.description_input.value).strip()
        config["footer_text"] = str(self.footer_input.value).strip()
        save_configs(CONFIGS)

        await interaction.response.send_message(
            "Textos do agradecimento atualizados com sucesso!",
            ephemeral=True,
        )


class SupporterAppearanceModal(discord.ui.Modal, title="Editar Aparência"):
    def __init__(self, guild_id: int):
        super().__init__()
        self.guild_id = guild_id
        config = get_guild_config(guild_id)

        self.color_input.default = str(config.get("color", "FF334B")).lstrip("#")
        self.thumbnail_input.default = str(config.get("thumbnail_url", ""))

    color_input = discord.ui.TextInput(
        label="Cor Hexadecimal (sem #)",
        placeholder="Exemplo: FF334B",
        min_length=6,
        max_length=6,
        required=True,
    )
    thumbnail_input = discord.ui.TextInput(
        label="URL da Thumbnail (canto superior direito)",
        placeholder="https://exemplo.com/imagem.png (ou vazio para ícone do server)",
        max_length=1000,
        required=False,
    )

    async def on_submit(self, interaction: discord.Interaction):
        color_text = str(self.color_input.value).strip().lstrip("#")
        if not re.fullmatch(r"[0-9a-fA-F]{6}", color_text):
            await interaction.response.send_message(
                "A cor precisa conter 6 caracteres hexadecimais válidos (ex: FF334B).",
                ephemeral=True,
            )
            return

        thumb_url = str(self.thumbnail_input.value).strip()
        if thumb_url and not thumb_url.startswith(("http://", "https://")):
            await interaction.response.send_message(
                "A URL da thumbnail deve começar com http:// ou https://.",
                ephemeral=True,
            )
            return

        config = get_guild_config(self.guild_id)
        config["color"] = color_text.upper()
        config["thumbnail_url"] = thumb_url
        save_configs(CONFIGS)

        await interaction.response.send_message(
            "Aparência atualizada com sucesso!",
            ephemeral=True,
        )


class SupporterTagModal(discord.ui.Modal, title="Configurar Server Tag"):
    def __init__(self, guild_id: int):
        super().__init__()
        self.guild_id = guild_id
        config = get_guild_config(guild_id)
        self.tag_input.default = str(config.get("tag", ""))

    tag_input = discord.ui.TextInput(
        label="Tag Exata do Servidor",
        placeholder="Exemplo: SPD",
        max_length=30,
        required=True,
    )

    async def on_submit(self, interaction: discord.Interaction):
        tag_text = str(self.tag_input.value).strip()
        if not tag_text:
            await interaction.response.send_message("Informe uma tag válida.", ephemeral=True)
            return

        config = get_guild_config(self.guild_id)
        config["tag"] = tag_text
        save_configs(CONFIGS)

        await interaction.response.send_message(
            f"Tag configurada para **{tag_text}**.",
            ephemeral=True,
        )


class SupporterChannelSelectView(discord.ui.View):
    def __init__(self, guild_id: int):
        super().__init__(timeout=120)
        self.guild_id = guild_id

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        channel_types=[discord.ChannelType.text],
        placeholder="Selecione o canal para enviar o agradecimento...",
    )
    async def channel_select(
        self, interaction: discord.Interaction, select: discord.ui.ChannelSelect
    ):
        selected_channel = select.values[0]
        config = get_guild_config(self.guild_id)
        config["channel_id"] = selected_channel.id
        save_configs(CONFIGS)
        await interaction.response.send_message(
            f"Canal de agradecimento definido para {selected_channel.mention}.",
            ephemeral=True,
        )


class SupporterRoleSelectView(discord.ui.View):
    def __init__(self, guild_id: int):
        super().__init__(timeout=120)
        self.guild_id = guild_id

    @discord.ui.select(
        cls=discord.ui.RoleSelect,
        placeholder="Selecione o cargo de apoiador...",
    )
    async def role_select(
        self, interaction: discord.Interaction, select: discord.ui.RoleSelect
    ):
        selected_role = select.values[0]
        if not selected_role.is_assignable():
            await interaction.response.send_message(
                "Não posso gerenciar este cargo porque ele está acima do meu cargo mais alto.",
                ephemeral=True,
            )
            return

        config = get_guild_config(self.guild_id)
        config["role_id"] = selected_role.id
        save_configs(CONFIGS)
        await interaction.response.send_message(
            f"Cargo de apoiador configurado para {selected_role.mention}.",
            ephemeral=True,
        )


class SupporterPanelView(discord.ui.View):
    def __init__(self, guild_id: int):
        super().__init__(timeout=300)
        self.guild_id = guild_id

    @discord.ui.button(label="Definir Tag", emoji="🏷️", style=discord.ButtonStyle.primary, row=0)
    async def set_tag_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(SupporterTagModal(self.guild_id))

    @discord.ui.button(label="Definir Cargo", emoji="👑", style=discord.ButtonStyle.primary, row=0)
    async def set_role_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(
            "Selecione abaixo o cargo que o apoiador receberá:",
            view=SupporterRoleSelectView(self.guild_id),
            ephemeral=True,
        )

    @discord.ui.button(label="Definir Canal", emoji="📢", style=discord.ButtonStyle.primary, row=0)
    async def set_channel_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(
            "Selecione abaixo o canal que receberá o anúncio de agradecimento:",
            view=SupporterChannelSelectView(self.guild_id),
            ephemeral=True,
        )

    @discord.ui.button(label="Editar Textos", emoji="📝", style=discord.ButtonStyle.secondary, row=1)
    async def set_texts_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(SupporterTextModal(self.guild_id))

    @discord.ui.button(label="Aparência & Thumbnail", emoji="🎨", style=discord.ButtonStyle.secondary, row=1)
    async def set_appearance_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(SupporterAppearanceModal(self.guild_id))

    @discord.ui.button(label="Testar Embed", emoji="👁️", style=discord.ButtonStyle.success, row=1)
    async def test_embed_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Apenas membros podem testar.", ephemeral=True)
            return

        config = get_guild_config(self.guild_id)
        role = interaction.guild.get_role(int(config.get("role_id") or 0))
        content, embed = build_supporter_embed(interaction.user, config, role)

        channel_id = config.get("channel_id")
        channel_info = f"<#{channel_id}>" if channel_id else "Não configurado"

        await interaction.response.send_message(
            content=f"**[PRÉVIA DE TESTE - Canal configurado: {channel_info}]**\n{content}",
            embed=embed,
            ephemeral=True,
        )


def build_panel_embed(guild: discord.Guild, config: dict) -> discord.Embed:
    tag = config.get("tag") or "Não configurada"
    role_id = config.get("role_id")
    role_text = f"<@&{role_id}>" if role_id else "Não configurado"
    channel_id = config.get("channel_id")
    channel_text = f"<#{channel_id}>" if channel_id else "Não configurado"
    color_hex = str(config.get("color", "FF334B")).lstrip("#")
    thumb = config.get("thumbnail_url") or "Ícone do servidor (padrão)"

    try:
        color_int = int(color_hex, 16)
    except ValueError:
        color_int = 0xFF334B

    embed = discord.Embed(
        title="⚙️ Painel do Sistema de Apoiadores",
        description="Configure o sistema que entrega cargo e envia anúncio quando um membro usa a server tag no perfil.",
        color=color_int,
    )
    embed.add_field(name="🏷️ Tag configurada", value=f"`{tag}`", inline=True)
    embed.add_field(name="👑 Cargo de apoiador", value=role_text, inline=True)
    embed.add_field(name="📢 Canal do anúncio", value=channel_text, inline=True)
    embed.add_field(name="🎨 Cor Hexadecimal", value=f"`#{color_hex}`", inline=True)
    embed.add_field(name="🖼️ Thumbnail", value=f"`{thumb[:50]}`", inline=True)
    embed.add_field(
        name="ℹ️ Variáveis disponíveis nos textos",
        value="`{member}` (menção) • `{member_id}` (ID) • `{tag}` (tag) • `{role}` (cargo) • `{guild}` (servidor)",
        inline=False,
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(text="Use os botões abaixo para configurar qualquer opção ou testar a mensagem.")
    return embed


def setup(bot, only_bot_owner):
    @bot.tree.command(
        name="configurar-apoiador",
        description="Configura a server tag, cargo e canal de agradecimento"
    )
    @app_commands.describe(
        tag="Texto exato da server tag (exemplo: SPD)",
        cargo="Cargo que será entregue ao apoiador",
        canal="Canal de texto onde a mensagem de agradecimento será enviada (opcional)"
    )
    @app_commands.check(only_bot_owner)
    async def configurar_apoiador(
        interaction: discord.Interaction,
        tag: str,
        cargo: discord.Role,
        canal: discord.TextChannel | None = None
    ):
        if interaction.guild is None:
            await interaction.response.send_message(
                "Este comando só pode ser usado dentro de um servidor.",
                ephemeral=True
            )
            return

        tag_clean = tag.strip()
        if not tag_clean:
            await interaction.response.send_message(
                "Informe uma server tag válida.",
                ephemeral=True
            )
            return

        if not cargo.is_assignable():
            await interaction.response.send_message(
                "Não consigo atribuir esse cargo. Ele precisa estar abaixo do meu cargo mais alto.",
                ephemeral=True
            )
            return

        config = get_guild_config(interaction.guild.id)
        config["tag"] = tag_clean
        config["role_id"] = cargo.id
        if canal is not None:
            config["channel_id"] = canal.id

        save_configs(CONFIGS)

        canal_msg = f" e canal {canal.mention}" if canal else " (defina o canal no `/apoiador-painel`)"
        await interaction.response.send_message(
            f"✅ Apoiador configurado com sucesso!\n"
            f"• **Tag:** `{tag_clean}`\n"
            f"• **Cargo:** {cargo.mention}\n"
            f"• **Canal de agradecimento:** {canal_msg}\n\n"
            f"💡 Use `/apoiador-painel` para personalizar os textos, cor, thumbnail e testar a embed!",
            view=SupporterPanelView(interaction.guild.id),
            ephemeral=True
        )

    @bot.tree.command(
        name="apoiador-painel",
        description="Abre o painel completo de configuração do sistema de apoiadores"
    )
    @app_commands.check(only_bot_owner)
    async def apoiador_painel(interaction: discord.Interaction):
        if interaction.guild is None:
            await interaction.response.send_message(
                "Este comando só pode ser usado dentro de um servidor.",
                ephemeral=True
            )
            return

        config = get_guild_config(interaction.guild.id)
        embed = build_panel_embed(interaction.guild, config)
        await interaction.response.send_message(
            embed=embed,
            view=SupporterPanelView(interaction.guild.id),
            ephemeral=True
        )

    @bot.listen("on_member_update")
    async def detect_supporter_tag(before: discord.Member, after: discord.Member):
        if after.bot or after.guild is None:
            return
        async with get_member_lock(after.id):
            await apply_supporter_logic(after)

    @bot.listen("on_member_join")
    async def check_supporter_on_join(member: discord.Member):
        if member.bot or member.guild is None:
            return
        async with get_member_lock(member.id):
            await apply_supporter_logic(member)

    return configurar_apoiador
