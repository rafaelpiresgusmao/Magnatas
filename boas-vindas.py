"""Configuração e envio de mensagens de boas-vindas."""

import json
import logging
import os
import re
from urllib.parse import urlparse

import discord
from discord import app_commands


CONFIG_FILE = "boas_vindas.json"
LOGGER = logging.getLogger(__name__)
DEFAULT_CONFIG = {
    "enabled": False,
    "channel_id": None,
    "role_id": None,
    "title": "Boas-vindas!",
    "description": "Boas vindas {member}, esperamos que goste do servidor!",
    "color": 0x5865F2,
    "image_url": "",
    "buttons": [],
}


def load_configs():
    if not os.path.exists(CONFIG_FILE):
        return {}
    with open(CONFIG_FILE, "r", encoding="utf-8") as file:
        configs = json.load(file)
    if not isinstance(configs, dict):
        raise ValueError(f"{CONFIG_FILE} precisa conter um objeto JSON.")
    return configs


CONFIGS = load_configs()


def guild_config(guild_id: int) -> dict:
    config = CONFIGS.setdefault(str(guild_id), {})
    for key, value in DEFAULT_CONFIG.items():
        config.setdefault(key, value.copy() if isinstance(value, list) else value)
    return config


def save_configs():
    with open(CONFIG_FILE, "w", encoding="utf-8") as file:
        json.dump(CONFIGS, file, ensure_ascii=False, indent=2)


def render_text(text: str, member: discord.Member) -> str:
    guild = member.guild
    replacements = {
        "{member}": member.mention,
        "{member_name}": discord.utils.escape_markdown(member.display_name),
        "{server}": discord.utils.escape_markdown(guild.name),
        "{member_count}": str(guild.member_count or 0),
    }
    for token, value in replacements.items():
        text = text.replace(token, value)
    return text


def welcome_embed(config: dict, member: discord.Member) -> discord.Embed:
    embed = discord.Embed(
        title=render_text(config["title"], member)[:256],
        description=render_text(config["description"], member)[:4096],
        color=config["color"],
    )
    if config["image_url"]:
        embed.set_image(url=config["image_url"])
    return embed


class WelcomeLinksView(discord.ui.View):
    def __init__(self, buttons: list[dict]):
        super().__init__(timeout=None)
        for button in buttons:
            self.add_item(
                discord.ui.Button(
                    label=button["label"],
                    url=button["url"],
                    style=discord.ButtonStyle.link,
                )
            )


async def send_welcome(
    channel,
    member: discord.Member,
    config: dict,
    mention_role=True,
    mention_member=True,
):
    role = member.guild.get_role(config["role_id"]) if config["role_id"] else None
    mentions = []
    if role is not None and mention_role:
        mentions.append(role.mention)
    if mention_member:
        mentions.append(member.mention)
    allowed_mentions = discord.AllowedMentions(
        everyone=False,
        users=[member] if mention_member else [],
        roles=[role] if role is not None and mention_role else [],
        replied_user=False,
    )
    view = WelcomeLinksView(config["buttons"]) if config["buttons"] else None
    await channel.send(
        content=" ".join(mentions) or None,
        embed=welcome_embed(config, member),
        view=view,
        allowed_mentions=allowed_mentions,
    )


def config_embed(guild: discord.Guild, config: dict) -> discord.Embed:
    channel = guild.get_channel(config["channel_id"]) if config["channel_id"] else None
    role = guild.get_role(config["role_id"]) if config["role_id"] else None
    embed = discord.Embed(
        title="⚙️ Configuração de boas-vindas",
        description=(
            "Configure a mensagem enviada quando alguém entrar no servidor. "
            "Use `{member}`, `{member_name}`, `{server}` e `{member_count}` "
            "no título ou na descrição."
        ),
        color=config["color"],
    )
    embed.add_field(
        name="Canal",
        value=channel.mention if isinstance(channel, discord.TextChannel) else "Não configurado",
        inline=True,
    )
    embed.add_field(
        name="Cargo engajador",
        value=role.mention if role is not None else "Não configurado",
        inline=True,
    )
    embed.add_field(
        name="Status",
        value="Ativado" if config["enabled"] else "Desativado",
        inline=True,
    )
    embed.add_field(
        name="Embed",
        value=f"**{config['title']}**\n{config['description'][:300]}",
        inline=False,
    )
    embed.add_field(name="Botões", value=str(len(config["buttons"])), inline=True)
    return embed


class WelcomeConfigView(discord.ui.View):
    def __init__(self, check_permission, guild_id: int):
        super().__init__(timeout=300)
        self.check_permission = check_permission
        config = guild_config(guild_id)
        self.toggle_enabled.label = "Desativar" if config["enabled"] else "Ativar"
        self.toggle_enabled.style = (
            discord.ButtonStyle.danger if config["enabled"] else discord.ButtonStyle.success
        )
        self.add_item(WelcomeChannelSelect(check_permission))
        self.add_item(WelcomeRoleSelect(check_permission))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if await self.check_permission(interaction):
            return True
        await interaction.response.send_message(
            "Você não tem permissão para configurar as boas-vindas.",
            ephemeral=True,
        )
        return False

    @discord.ui.button(label="Editar embed", style=discord.ButtonStyle.primary, emoji="📝", row=2)
    async def edit_embed(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(WelcomeEmbedModal(interaction.guild.id))

    @discord.ui.button(label="Configurar botões", style=discord.ButtonStyle.secondary, emoji="🔗", row=2)
    async def edit_buttons(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(WelcomeButtonsModal(interaction.guild.id))

    @discord.ui.button(label="Remover cargo", style=discord.ButtonStyle.secondary, emoji="➖", row=2)
    async def remove_role(self, interaction: discord.Interaction, button: discord.ui.Button):
        config = guild_config(interaction.guild.id)
        config["role_id"] = None
        save_configs()
        await interaction.response.edit_message(
            embed=config_embed(interaction.guild, config),
            view=WelcomeConfigView(self.check_permission, interaction.guild.id),
        )

    @discord.ui.button(label="Ativar", style=discord.ButtonStyle.success, emoji="✅", row=3)
    async def toggle_enabled(self, interaction: discord.Interaction, button: discord.ui.Button):
        config = guild_config(interaction.guild.id)
        if not config["enabled"] and not isinstance(
            interaction.guild.get_channel(config["channel_id"])
            if config["channel_id"] else None,
            discord.TextChannel,
        ):
            await interaction.response.send_message(
                "Selecione um canal de texto antes de ativar as boas-vindas.",
                ephemeral=True,
            )
            return
        config["enabled"] = not config["enabled"]
        save_configs()
        await interaction.response.edit_message(
            embed=config_embed(interaction.guild, config),
            view=WelcomeConfigView(self.check_permission, interaction.guild.id),
        )

    @discord.ui.button(label="Enviar teste", style=discord.ButtonStyle.primary, emoji="📨", row=3)
    async def send_test(self, interaction: discord.Interaction, button: discord.ui.Button):
        config = guild_config(interaction.guild.id)
        channel = (
            interaction.guild.get_channel(config["channel_id"])
            if config["channel_id"] else None
        )
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message(
                "Selecione um canal de texto antes de enviar um teste.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        try:
            await send_welcome(
                channel,
                interaction.user,
                config,
                mention_role=False,
                mention_member=False,
            )
        except discord.Forbidden:
            await interaction.edit_original_response(
                content="Não tenho permissão para enviar mensagens nesse canal."
            )
            return
        except discord.HTTPException:
            await interaction.edit_original_response(
                content="O Discord recusou o envio do teste. Tente novamente."
            )
            return
        await interaction.edit_original_response(content="Mensagem de teste enviada.")

    @discord.ui.button(label="Prévia", style=discord.ButtonStyle.secondary, emoji="👁️", row=3)
    async def preview(self, interaction: discord.Interaction, button: discord.ui.Button):
        config = guild_config(interaction.guild.id)
        embed = welcome_embed(config, interaction.user)
        if config["buttons"]:
            await interaction.response.send_message(
                embed=embed,
                view=WelcomeLinksView(config["buttons"]),
                allowed_mentions=discord.AllowedMentions.none(),
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            embed=embed,
            allowed_mentions=discord.AllowedMentions.none(),
            ephemeral=True,
        )


class WelcomeChannelSelect(discord.ui.ChannelSelect):
    def __init__(self, check_permission):
        super().__init__(
            channel_types=[discord.ChannelType.text, discord.ChannelType.news],
            placeholder="Selecione o canal de boas-vindas",
            row=0,
        )
        self.check_permission = check_permission

    async def callback(self, interaction: discord.Interaction):
        channel = self.values[0]
        if (
            interaction.guild is None
            or channel.guild_id != interaction.guild.id
            or channel.type not in (discord.ChannelType.text, discord.ChannelType.news)
        ):
            await interaction.response.send_message(
                "Selecione um canal de texto deste servidor.",
                ephemeral=True,
            )
            return
        config = guild_config(interaction.guild.id)
        config["channel_id"] = channel.id
        save_configs()
        await interaction.response.edit_message(
            embed=config_embed(interaction.guild, config),
            view=WelcomeConfigView(self.check_permission, interaction.guild.id),
        )


class WelcomeRoleSelect(discord.ui.RoleSelect):
    def __init__(self, check_permission):
        super().__init__(placeholder="Selecione o cargo engajador", row=1)
        self.check_permission = check_permission

    async def callback(self, interaction: discord.Interaction):
        config = guild_config(interaction.guild.id)
        config["role_id"] = self.values[0].id
        save_configs()
        await interaction.response.edit_message(
            embed=config_embed(interaction.guild, config),
            view=WelcomeConfigView(self.check_permission, interaction.guild.id),
        )


class WelcomeEmbedModal(discord.ui.Modal, title="Editar embed de boas-vindas"):
    title_input = discord.ui.TextInput(label="Título", max_length=256)
    description_input = discord.ui.TextInput(
        label="Descrição",
        style=discord.TextStyle.paragraph,
        max_length=4000,
    )
    color_input = discord.ui.TextInput(label="Cor hexadecimal (sem #)", max_length=6)
    image_input = discord.ui.TextInput(
        label="URL da imagem (opcional)",
        required=False,
        max_length=1000,
    )

    def __init__(self, guild_id: int):
        super().__init__()
        self.guild_id = guild_id
        config = guild_config(guild_id)
        self.title_input.default = config["title"]
        self.description_input.default = config["description"]
        self.color_input.default = f"{config['color']:06X}"
        self.image_input.default = config["image_url"]

    async def on_submit(self, interaction: discord.Interaction):
        color_text = str(self.color_input.value).strip().lstrip("#")
        image_url = str(self.image_input.value).strip()
        if not re.fullmatch(r"[0-9a-fA-F]{6}", color_text):
            await interaction.response.send_message(
                "A cor precisa ter 6 caracteres hexadecimais, por exemplo: 5865F2.",
                ephemeral=True,
            )
            return
        parsed_image_url = urlparse(image_url)
        if image_url and (
            parsed_image_url.scheme not in ("http", "https")
            or not parsed_image_url.netloc
        ):
            await interaction.response.send_message(
                "A imagem precisa ser um link começando com http:// ou https://.",
                ephemeral=True,
            )
            return
        config = guild_config(self.guild_id)
        config["title"] = str(self.title_input.value).strip()
        config["description"] = str(self.description_input.value).strip()
        config["color"] = int(color_text, 16)
        config["image_url"] = image_url
        save_configs()
        await interaction.response.send_message(
            "Embed de boas-vindas salva.",
            ephemeral=True,
        )


class WelcomeButtonsModal(discord.ui.Modal, title="Configurar botões"):
    buttons_input = discord.ui.TextInput(
        label="Um botão por linha: texto | URL",
        placeholder="Sorteios | https://exemplo.com/sorteios",
        style=discord.TextStyle.paragraph,
        required=False,
        max_length=4000,
    )

    def __init__(self, guild_id: int):
        super().__init__()
        self.guild_id = guild_id
        buttons = guild_config(guild_id)["buttons"]
        self.buttons_input.default = "\n".join(
            f"{button['label']} | {button['url']}" for button in buttons
        )

    async def on_submit(self, interaction: discord.Interaction):
        lines = [
            line.strip()
            for line in str(self.buttons_input.value).splitlines()
            if line.strip()
        ]
        if len(lines) > 5:
            await interaction.response.send_message(
                "Configure no máximo 5 botões.",
                ephemeral=True,
            )
            return
        buttons = []
        for line in lines:
            label, separator, url = line.partition("|")
            label = label.strip()
            url = url.strip()
            parsed_url = urlparse(url)
            if (
                not separator
                or not label
                or len(label) > 80
                or parsed_url.scheme not in ("http", "https")
                or not parsed_url.netloc
            ):
                await interaction.response.send_message(
                    "Formato inválido. Use `Texto do botão | https://endereco` "
                    "em cada linha.",
                    ephemeral=True,
                )
                return
            buttons.append({"label": label, "url": url})
        config = guild_config(self.guild_id)
        config["buttons"] = buttons
        save_configs()
        await interaction.response.send_message(
            "Botões salvos." if buttons else "Botões removidos.",
            ephemeral=True,
        )


def setup(bot, only_bot_owner):
    @bot.tree.command(
        name="boas-vindas",
        description="Configura as mensagens de boas-vindas do servidor",
    )
    @app_commands.check(only_bot_owner)
    async def boas_vindas(interaction: discord.Interaction):
        if interaction.guild is None:
            await interaction.response.send_message(
                "Este comando só pode ser usado dentro de um servidor.",
                ephemeral=True,
            )
            return
        config = guild_config(interaction.guild.id)
        await interaction.response.send_message(
            embed=config_embed(interaction.guild, config),
            view=WelcomeConfigView(only_bot_owner, interaction.guild.id),
            ephemeral=True,
        )

    @bot.listen("on_member_join")
    async def send_member_welcome(member: discord.Member):
        config = guild_config(member.guild.id)
        if not config["enabled"] or not config["channel_id"]:
            return
        channel = member.guild.get_channel(config["channel_id"])
        if not isinstance(channel, discord.TextChannel):
            LOGGER.warning(
                "Canal de boas-vindas %s não encontrado no servidor %s.",
                config["channel_id"],
                member.guild.id,
            )
            return
        try:
            await send_welcome(channel, member, config)
        except discord.HTTPException:
            LOGGER.exception(
                "Falha ao enviar boas-vindas para o membro %s no servidor %s.",
                member.id,
                member.guild.id,
            )

    return boas_vindas
