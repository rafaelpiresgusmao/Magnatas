"""Painel configurável para liberação de whitelist."""

import json
import logging
import os
import re

import discord
from discord import app_commands


DATA_FILE = "wl.json"
LOGGER = logging.getLogger(__name__)


def load_data() -> dict:
    if not os.path.exists(DATA_FILE):
        return {"guilds": {}}
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)
    except (json.JSONDecodeError, OSError):
        LOGGER.exception("Não foi possível carregar as configurações da WL.")
        return {"guilds": {}}
    if not isinstance(data, dict) or not isinstance(data.get("guilds", {}), dict):
        LOGGER.error("O arquivo de configurações da WL não contém um objeto válido.")
        return {"guilds": {}}
    data.setdefault("guilds", {})
    return data


def save_data() -> None:
    with open(DATA_FILE, "w", encoding="utf-8") as file:
        json.dump(DATA, file, ensure_ascii=False, indent=2)


DATA = load_data()


def get_guild_config(guild_id: int) -> dict:
    guilds = DATA["guilds"]
    config = guilds.get(str(guild_id))
    if not isinstance(config, dict):
        config = {}
        guilds[str(guild_id)] = config

    defaults = {
        "panel_title": "Liberar WL",
        "panel_description": "Clique no botão abaixo para iniciar sua liberação.",
        "rules_title": "Regras da cidade",
        "rules": "",
        "color": 0x5865F2,
        "panel_channel_id": None,
        "panel_message_id": None,
        "results_channel_id": None,
        "role_id": None,
        "staff_role_id": None,
        "pending_requests": {},
        "roblox_friend_users": [],
    }
    for key, value in defaults.items():
        config.setdefault(key, value)
    if not isinstance(config["pending_requests"], dict):
        config["pending_requests"] = {}
    if not isinstance(config["roblox_friend_users"], list):
        config["roblox_friend_users"] = []
    else:
        config["roblox_friend_users"] = [
            username
            for username in config["roblox_friend_users"]
            if isinstance(username, str)
        ]
    return config


def valid_roblox_username(username: str) -> bool:
    return (
        3 <= len(username) <= 20
        and re.fullmatch(r"[A-Za-z0-9_]+", username) is not None
        and not username.startswith("_")
        and not username.endswith("_")
        and username.count("_") <= 1
    )


def config_embed(guild: discord.Guild, config: dict) -> discord.Embed:
    panel_channel = guild.get_channel(config["panel_channel_id"]) if config["panel_channel_id"] else None
    results_channel = guild.get_channel(config["results_channel_id"]) if config["results_channel_id"] else None
    role = guild.get_role(config["role_id"]) if config["role_id"] else None
    staff_role = guild.get_role(config["staff_role_id"]) if config["staff_role_id"] else None
    rules_preview = config["rules"][:700] or "Ainda não configuradas."
    friend_users = config["roblox_friend_users"]
    friend_preview = "\n".join(friend_users[:12]) or "Nenhum nick cadastrado."
    if len(friend_users) > 12:
        friend_preview += f"\n… e mais {len(friend_users) - 12} nick(s)."
    embed = discord.Embed(
        title="⚙️ Configuração da liberação de WL",
        description=(
            f"**Embed do painel:** {config['panel_title']}\n"
            f"{config['panel_description'][:500]}\n\n"
            f"**Embed das regras:** {config['rules_title']}\n"
            f"{rules_preview}\n\n"
            f"**Canal do painel:** {panel_channel.mention if panel_channel else 'Não configurado'}\n"
            f"**Canal de atendimento:** {results_channel.mention if results_channel else 'Não configurado'}\n"
            f"**Cargo liberado:** {role.mention if role else 'Não configurado'}\n"
            f"**Cargo de staff:** {staff_role.mention if staff_role else 'Não configurado'}"
        ),
        color=config["color"],
    )
    embed.add_field(
        name=f"Amizades Roblox ({len(friend_users)})",
        value=friend_preview,
        inline=False,
    )
    embed.set_footer(text="Edite as embeds, configure os destinos e publique o painel para os membros.")
    return embed


def panel_embed(config: dict) -> discord.Embed:
    return discord.Embed(
        title=config["panel_title"],
        description=config["panel_description"],
        color=config["color"],
    )


class WLEmbedConfigModal(discord.ui.Modal, title="Editar embeds da WL"):
    panel_title_input = discord.ui.TextInput(label="Título do painel", max_length=256)
    panel_description_input = discord.ui.TextInput(
        label="Descrição do painel",
        style=discord.TextStyle.paragraph,
        max_length=1000,
    )
    rules_title_input = discord.ui.TextInput(label="Título das regras", max_length=256)
    rules_input = discord.ui.TextInput(
        label="Regras (obrigatório para publicar)",
        style=discord.TextStyle.paragraph,
        max_length=4000,
    )
    color_input = discord.ui.TextInput(label="Cor hexadecimal sem #", max_length=6)

    def __init__(self, guild_id: int):
        super().__init__()
        self.guild_id = guild_id
        config = get_guild_config(guild_id)
        self.panel_title_input.default = config["panel_title"]
        self.panel_description_input.default = config["panel_description"]
        self.rules_title_input.default = config["rules_title"]
        self.rules_input.default = config["rules"]
        self.color_input.default = f"{config['color']:06X}"

    async def on_submit(self, interaction: discord.Interaction):
        color_text = str(self.color_input.value).strip().lstrip("#")
        if len(color_text) != 6 or any(char not in "0123456789abcdefABCDEF" for char in color_text):
            await interaction.response.send_message(
                "A cor precisa ter exatamente 6 caracteres hexadecimais.",
                ephemeral=True,
            )
            return

        config = get_guild_config(self.guild_id)
        config.update(
            {
                "panel_title": str(self.panel_title_input.value).strip(),
                "panel_description": str(self.panel_description_input.value).strip(),
                "rules_title": str(self.rules_title_input.value).strip(),
                "rules": str(self.rules_input.value).strip(),
                "color": int(color_text, 16),
            }
        )
        save_data()
        await show_config(interaction)


class WLChannelsConfigModal(discord.ui.Modal, title="Configurar canais e cargos"):
    panel_channel_id = discord.ui.TextInput(
        label="ID do canal do painel",
        placeholder="ID do canal de texto",
        max_length=25,
    )
    results_channel_id = discord.ui.TextInput(
        label="ID do canal de avisos",
        placeholder="ID do canal de texto",
        max_length=25,
    )
    role_id = discord.ui.TextInput(
        label="ID do cargo dado ao concluir",
        placeholder="ID do cargo",
        max_length=25,
    )
    staff_role_id = discord.ui.TextInput(
        label="ID do cargo de staff responsável",
        placeholder="ID do cargo que receberá os atendimentos",
        max_length=25,
    )

    def __init__(self, guild_id: int):
        super().__init__()
        self.guild_id = guild_id
        config = get_guild_config(guild_id)
        self.panel_channel_id.default = str(config["panel_channel_id"] or "")
        self.results_channel_id.default = str(config["results_channel_id"] or "")
        self.role_id.default = str(config["role_id"] or "")
        self.staff_role_id.default = str(config["staff_role_id"] or "")

    async def on_submit(self, interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message(
                "Esta configuração só pode ser usada em um servidor.",
                ephemeral=True,
            )
            return

        values = {
            "panel_channel_id": str(self.panel_channel_id.value).strip(),
            "results_channel_id": str(self.results_channel_id.value).strip(),
            "role_id": str(self.role_id.value).strip(),
            "staff_role_id": str(self.staff_role_id.value).strip(),
        }
        if any(not value.isdecimal() for value in values.values()):
            await interaction.response.send_message(
                "Informe IDs numéricos válidos para os canais e o cargo.",
                ephemeral=True,
            )
            return

        panel_channel = guild.get_channel(int(values["panel_channel_id"]))
        results_channel = guild.get_channel(int(values["results_channel_id"]))
        role = guild.get_role(int(values["role_id"]))
        staff_role = guild.get_role(int(values["staff_role_id"]))
        if not isinstance(panel_channel, discord.TextChannel):
            await interaction.response.send_message(
                "O ID do painel não corresponde a um canal de texto deste servidor.",
                ephemeral=True,
            )
            return
        if not isinstance(results_channel, discord.TextChannel):
            await interaction.response.send_message(
                "O ID de avisos não corresponde a um canal de texto deste servidor.",
                ephemeral=True,
            )
            return
        if role is None or role.is_default():
            await interaction.response.send_message(
                "O ID informado não corresponde a um cargo atribuível deste servidor.",
                ephemeral=True,
            )
            return
        if staff_role is None or staff_role.is_default():
            await interaction.response.send_message(
                "O ID informado não corresponde a um cargo de staff deste servidor.",
                ephemeral=True,
            )
            return

        config = get_guild_config(guild.id)
        if config["panel_channel_id"] != panel_channel.id:
            config["panel_message_id"] = None
        config.update(
            {
                "panel_channel_id": panel_channel.id,
                "results_channel_id": results_channel.id,
                "role_id": role.id,
                "staff_role_id": staff_role.id,
            }
        )
        save_data()
        await show_config(interaction)


class AddRobloxFriendModal(discord.ui.Modal, title="Adicionar nick Roblox"):
    username_input = discord.ui.TextInput(
        label="Nick Roblox do moderador",
        placeholder="Exemplo: Moderador123",
        min_length=3,
        max_length=20,
    )

    def __init__(self, guild_id: int):
        super().__init__()
        self.guild_id = guild_id

    async def on_submit(self, interaction: discord.Interaction):
        username = str(self.username_input.value).strip()
        if not valid_roblox_username(username):
            await interaction.response.send_message(
                "Informe um nick Roblox válido, com 3 a 20 letras, números ou um único _, sem _ nas pontas.",
                ephemeral=True,
            )
            return
        if interaction.guild is None or interaction.guild.id != self.guild_id:
            await interaction.response.send_message("Use este formulário no servidor em que foi aberto.", ephemeral=True)
            return

        config = get_guild_config(self.guild_id)
        if any(existing.casefold() == username.casefold() for existing in config["roblox_friend_users"]):
            await interaction.response.send_message("Esse nick já está cadastrado.", ephemeral=True)
            return
        config["roblox_friend_users"].append(username)
        save_data()
        await show_config(interaction, notice=f"Nick Roblox **{username}** adicionado.")


class RemoveRobloxFriendModal(discord.ui.Modal, title="Remover nick Roblox"):
    username_input = discord.ui.TextInput(
        label="Nick Roblox a remover",
        placeholder="Digite o nick cadastrado exatamente",
        min_length=3,
        max_length=20,
    )

    def __init__(self, guild_id: int):
        super().__init__()
        self.guild_id = guild_id

    async def on_submit(self, interaction: discord.Interaction):
        username = str(self.username_input.value).strip()
        if interaction.guild is None or interaction.guild.id != self.guild_id:
            await interaction.response.send_message("Use este formulário no servidor em que foi aberto.", ephemeral=True)
            return

        config = get_guild_config(self.guild_id)
        matched_username = next(
            (
                existing
                for existing in config["roblox_friend_users"]
                if existing.casefold() == username.casefold()
            ),
            None,
        )
        if matched_username is None:
            await interaction.response.send_message("Esse nick não está cadastrado.", ephemeral=True)
            return
        config["roblox_friend_users"].remove(matched_username)
        save_data()
        await show_config(interaction, notice=f"Nick Roblox **{matched_username}** removido.")


async def show_config(interaction: discord.Interaction, notice: str | None = None):
    if interaction.guild is None:
        await interaction.response.send_message(
            "Este comando só pode ser usado em um servidor.",
            ephemeral=True,
        )
        return
    config = get_guild_config(interaction.guild.id)
    await interaction.response.send_message(
        content=notice,
        embed=config_embed(interaction.guild, config),
        view=WLConfigView(),
        ephemeral=True,
    )


WL_MEMBERS_PER_PAGE = 20


def wl_members_embed(
    members: list[discord.Member],
    role: discord.Role,
    color: int,
    page: int,
) -> discord.Embed:
    page_count = max(1, (len(members) + WL_MEMBERS_PER_PAGE - 1) // WL_MEMBERS_PER_PAGE)
    start = page * WL_MEMBERS_PER_PAGE
    displayed_members = members[start:start + WL_MEMBERS_PER_PAGE]
    member_list = "\n".join(
        f"• {member.mention} — {discord.utils.escape_markdown(member.display_name)}"
        for member in displayed_members
    )
    embed = discord.Embed(
        title="Membros com WL liberada",
        description=member_list or "Nenhum membro está com a WL liberada.",
        color=color,
    )
    embed.set_footer(text=f"Cargo: {role.name} • {len(members)} membro(s) • Página {page + 1}/{page_count}")
    return embed


class WLMembersView(discord.ui.View):
    def __init__(
        self,
        owner_id: int,
        members: list[discord.Member],
        role: discord.Role,
        color: int,
    ):
        super().__init__(timeout=300)
        self.owner_id = owner_id
        self.members = members
        self.role = role
        self.color = color
        self.page = 0
        page_count = max(1, (len(members) + WL_MEMBERS_PER_PAGE - 1) // WL_MEMBERS_PER_PAGE)
        self.previous_page.disabled = True
        self.next_page.disabled = page_count <= 1

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.owner_id:
            return True
        await interaction.response.send_message(
            "Somente quem abriu a lista pode navegar pelas páginas.",
            ephemeral=True,
        )
        return False

    @discord.ui.button(label="Anterior", style=discord.ButtonStyle.secondary, emoji="⬅️")
    async def previous_page(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page = max(0, self.page - 1)
        self.previous_page.disabled = self.page == 0
        self.next_page.disabled = self.page >= (
            (len(self.members) + WL_MEMBERS_PER_PAGE - 1) // WL_MEMBERS_PER_PAGE - 1
        )
        await interaction.response.edit_message(
            embed=wl_members_embed(self.members, self.role, self.color, self.page),
            view=self,
        )

    @discord.ui.button(label="Próxima", style=discord.ButtonStyle.secondary, emoji="➡️")
    async def next_page(self, interaction: discord.Interaction, button: discord.ui.Button):
        page_count = max(1, (len(self.members) + WL_MEMBERS_PER_PAGE - 1) // WL_MEMBERS_PER_PAGE)
        self.page = min(page_count - 1, self.page + 1)
        self.previous_page.disabled = self.page == 0
        self.next_page.disabled = self.page == page_count - 1
        await interaction.response.edit_message(
            embed=wl_members_embed(self.members, self.role, self.color, self.page),
            view=self,
        )


async def show_wl_members(interaction: discord.Interaction):
    guild = interaction.guild
    if guild is None:
        await interaction.response.send_message(
            "Esta lista só pode ser consultada em um servidor.",
            ephemeral=True,
        )
        return

    config = get_guild_config(guild.id)
    role = guild.get_role(config["role_id"]) if config["role_id"] else None
    if role is None:
        await interaction.response.send_message(
            "Configure primeiro o cargo de WL liberada no painel.",
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True)
    try:
        members = [
            member
            async for member in guild.fetch_members(limit=None)
            if role in member.roles
        ]
    except (discord.Forbidden, discord.HTTPException):
        LOGGER.exception("Falha ao buscar membros com WL (servidor %s).", guild.id)
        await interaction.edit_original_response(
            content=(
                "Não foi possível buscar os membros do servidor. "
                "Verifique se a intenção privilegiada de membros está ativada no Discord Developer Portal."
            ),
            embed=None,
            view=None,
        )
        return

    members.sort(key=lambda member: (member.display_name.casefold(), member.id))
    view = WLMembersView(interaction.user.id, members, role, config["color"]) if members else None
    await interaction.edit_original_response(
        content=None,
        embed=wl_members_embed(members, role, config["color"], 0),
        view=view,
    )


class WLConfigView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=300)

    @discord.ui.button(label="Editar embeds e regras", style=discord.ButtonStyle.primary, emoji="✏️")
    async def edit_embeds(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.guild is None:
            await interaction.response.send_message("Use este botão em um servidor.", ephemeral=True)
            return
        await interaction.response.send_modal(WLEmbedConfigModal(interaction.guild.id))

    @discord.ui.button(label="Configurar canais e cargos", style=discord.ButtonStyle.secondary, emoji="📍")
    async def configure_targets(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.guild is None:
            await interaction.response.send_message("Use este botão em um servidor.", ephemeral=True)
            return
        await interaction.response.send_modal(WLChannelsConfigModal(interaction.guild.id))

    @discord.ui.button(label="Adicionar nick Roblox", style=discord.ButtonStyle.success, emoji="➕")
    async def add_friend_username(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.guild is None:
            await interaction.response.send_message("Use este botão em um servidor.", ephemeral=True)
            return
        await interaction.response.send_modal(AddRobloxFriendModal(interaction.guild.id))

    @discord.ui.button(label="Remover nick Roblox", style=discord.ButtonStyle.danger, emoji="➖")
    async def remove_friend_username(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.guild is None:
            await interaction.response.send_message("Use este botão em um servidor.", ephemeral=True)
            return
        if not get_guild_config(interaction.guild.id)["roblox_friend_users"]:
            await interaction.response.send_message("Não há nicks Roblox cadastrados para remover.", ephemeral=True)
            return
        await interaction.response.send_modal(RemoveRobloxFriendModal(interaction.guild.id))

    @discord.ui.button(
        label="Ver membros com WL",
        style=discord.ButtonStyle.secondary,
        emoji="👥",
        row=1,
    )
    async def list_wl_members(self, interaction: discord.Interaction, button: discord.ui.Button):
        await show_wl_members(interaction)

    @discord.ui.button(label="Publicar painel", style=discord.ButtonStyle.success, emoji="📨")
    async def publish_panel(self, interaction: discord.Interaction, button: discord.ui.Button):
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message("Use este botão em um servidor.", ephemeral=True)
            return
        config = get_guild_config(guild.id)
        if not config["rules"].strip():
            await interaction.response.send_message(
                "Configure as regras antes de publicar o painel.",
                ephemeral=True,
            )
            return
        if (
            not config["panel_channel_id"]
            or not config["results_channel_id"]
            or not config["role_id"]
            or not config["staff_role_id"]
            or not config["roblox_friend_users"]
        ):
            await interaction.response.send_message(
                "Configure os canais, os cargos e pelo menos um nick Roblox de moderador antes de publicar.",
                ephemeral=True,
            )
            return

        channel = guild.get_channel(config["panel_channel_id"])
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message("O canal do painel não está disponível.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        try:
            message = None
            if config["panel_message_id"]:
                try:
                    message = await channel.fetch_message(config["panel_message_id"])
                except discord.NotFound:
                    message = None
            if message is None:
                message = await channel.send(embed=panel_embed(config), view=WLPanelView())
            else:
                await message.edit(embed=panel_embed(config), view=WLPanelView())
        except discord.Forbidden:
            await interaction.followup.send(
                "Não tenho permissão para enviar ou editar mensagens no canal do painel.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            LOGGER.exception("Falha ao publicar o painel da WL no servidor %s.", guild.id)
            await interaction.followup.send(
                "O Discord não conseguiu publicar o painel. Tente novamente.",
                ephemeral=True,
            )
            return

        config["panel_message_id"] = message.id
        save_data()
        await interaction.followup.send(f"Painel publicado em {channel.mention}.", ephemeral=True)


class WLPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Iniciar liberação",
        style=discord.ButtonStyle.primary,
        emoji="✅",
        custom_id="wl:iniciar",
    )
    async def start(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.guild is None:
            await interaction.response.send_message("A liberação só pode ser feita em um servidor.", ephemeral=True)
            return
        config = get_guild_config(interaction.guild.id)
        if (
            not config["rules"].strip()
            or not config["role_id"]
            or not config["results_channel_id"]
            or not config["staff_role_id"]
            or not config["roblox_friend_users"]
        ):
            await interaction.response.send_message(
                "A liberação está temporariamente indisponível. Avise a equipe do servidor.",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(RobloxNickModal(interaction.guild.id, interaction.user.id))


class RobloxNickModal(discord.ui.Modal, title="Liberar WL"):
    nick_input = discord.ui.TextInput(
        label="Nick no Roblox",
        placeholder="Digite seu nick exatamente como aparece no Roblox",
        min_length=3,
        max_length=20,
    )

    def __init__(self, guild_id: int, member_id: int):
        super().__init__()
        self.guild_id = guild_id
        self.member_id = member_id

    async def on_submit(self, interaction: discord.Interaction):
        nick = str(self.nick_input.value).strip()
        if not valid_roblox_username(nick):
            await interaction.response.send_message(
                "Informe um nick Roblox válido: de 3 a 20 caracteres, usando letras, números e no máximo um _, sem _ nas pontas.",
                ephemeral=True,
            )
            return

        embed = discord.Embed(
            title="Confirme seu nick",
            description=f"Seu nick no Roblox está correto?\n\n**{discord.utils.escape_markdown(nick)}**",
            color=get_guild_config(self.guild_id)["color"],
        )
        await interaction.response.send_message(
            embed=embed,
            view=NickConfirmView(self.guild_id, self.member_id, nick),
            ephemeral=True,
        )


class NickConfirmView(discord.ui.View):
    def __init__(self, guild_id: int, member_id: int, nick: str):
        super().__init__(timeout=300)
        self.guild_id = guild_id
        self.member_id = member_id
        self.nick = nick

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.member_id and interaction.guild_id == self.guild_id:
            return True
        await interaction.response.send_message(
            "Este formulário pertence a outro membro.",
            ephemeral=True,
        )
        return False

    @discord.ui.button(label="Sim, continuar", style=discord.ButtonStyle.success, emoji="✅")
    async def confirm_nick(self, interaction: discord.Interaction, button: discord.ui.Button):
        config = get_guild_config(self.guild_id)
        rules_embed = discord.Embed(
            title=config["rules_title"],
            description=config["rules"],
            color=config["color"],
        )
        rules_embed.add_field(name="Nick no Roblox", value=self.nick, inline=False)
        await interaction.response.edit_message(
            content="Leia as regras e confirme que está ciente de todas elas.",
            embed=rules_embed,
            view=RulesConfirmView(self.guild_id, self.member_id, self.nick),
        )

    @discord.ui.button(label="Corrigir nick", style=discord.ButtonStyle.secondary, emoji="✏️")
    async def correct_nick(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(RobloxNickModal(self.guild_id, self.member_id))


class RulesConfirmView(discord.ui.View):
    def __init__(self, guild_id: int, member_id: int, nick: str):
        super().__init__(timeout=300)
        self.guild_id = guild_id
        self.member_id = member_id
        self.nick = nick

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.member_id and interaction.guild_id == self.guild_id:
            return True
        await interaction.response.send_message(
            "Este formulário pertence a outro membro.",
            ephemeral=True,
        )
        return False

    @discord.ui.button(
        label="Li e estou ciente de todas as regras",
        style=discord.ButtonStyle.success,
        emoji="✅",
    )
    async def accept_rules(self, interaction: discord.Interaction, button: discord.ui.Button):
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message("A liberação só pode ser feita em um servidor.", ephemeral=True)
            return
        config = get_guild_config(self.guild_id)
        role = guild.get_role(config["role_id"]) if config["role_id"] else None
        if role is None or not config["roblox_friend_users"]:
            await interaction.response.send_message(
                "A liberação está sem configuração ou sem nicks Roblox de moderadores. Avise a equipe.",
                ephemeral=True,
            )
            return
        if not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message(
                "Não foi possível identificar seu membro no servidor.",
                ephemeral=True,
            )
            return
        if role in interaction.user.roles:
            await interaction.response.edit_message(
                content="Você já concluiu sua liberação.",
                embed=None,
                view=None,
            )
            return
        if await resolve_existing_request(interaction, guild, config, self.member_id):
            return

        await interaction.response.edit_message(
            content=(
                "Selecione o moderador para quem você enviou a solicitação de amizade. "
                "Depois, clique em **Já solicitei** para avisar a staff."
            ),
            embed=friend_usernames_embed(config, self.nick, page=0),
            view=FriendRequestView(self.guild_id, self.member_id, self.nick),
        )


FRIEND_USERNAMES_PER_PAGE = 15


def friend_usernames_embed(config: dict, nick: str, page: int) -> discord.Embed:
    usernames = config["roblox_friend_users"]
    page_count = max(1, (len(usernames) + FRIEND_USERNAMES_PER_PAGE - 1) // FRIEND_USERNAMES_PER_PAGE)
    page = min(max(page, 0), page_count - 1)
    start = page * FRIEND_USERNAMES_PER_PAGE
    displayed_usernames = usernames[start:start + FRIEND_USERNAMES_PER_PAGE]
    username_list = "\n".join(f"• `{username}`" for username in displayed_usernames)
    embed = discord.Embed(
        title="🤝 Solicite amizade no Roblox",
        description=(
            "Selecione o moderador para quem você enviou a solicitação de amizade. "
            "Depois, confirme no botão abaixo.\n\n"
            f"{username_list}"
        ),
        color=config["color"],
    )
    embed.add_field(name="Seu nick no Roblox", value=nick, inline=False)
    if page_count > 1:
        embed.set_footer(text=f"Página {page + 1}/{page_count} • {len(usernames)} moderadores")
    else:
        embed.set_footer(text=f"{len(usernames)} moderador(es) disponível(is)")
    return embed


async def resolve_existing_request(
    interaction: discord.Interaction,
    guild: discord.Guild,
    config: dict,
    member_id: int,
) -> bool:
    request_key = str(member_id)
    pending = config["pending_requests"].get(request_key)
    if not pending:
        return False
    if isinstance(pending, dict) and pending.get("status") == "sending":
        await interaction.response.edit_message(
            content="Seu atendimento está sendo enviado. Aguarde alguns instantes.",
            embed=None,
            view=None,
        )
        return True

    channel_id = pending.get("channel_id") if isinstance(pending, dict) else None
    message_id = pending.get("message_id") if isinstance(pending, dict) else None
    channel = guild.get_channel(channel_id) if channel_id else None
    if not isinstance(channel, discord.TextChannel) or not isinstance(message_id, int):
        config["pending_requests"].pop(request_key, None)
        try:
            save_data()
        except OSError:
            LOGGER.exception("Não foi possível limpar uma solicitação WL inválida (servidor %s).", guild.id)
        return False

    try:
        case_message = await channel.fetch_message(message_id)
    except discord.NotFound:
        config["pending_requests"].pop(request_key, None)
        try:
            save_data()
        except OSError:
            LOGGER.exception("Não foi possível limpar uma solicitação WL removida (servidor %s).", guild.id)
        return False
    except discord.Forbidden:
        await interaction.response.send_message(
            "Há uma solicitação anterior, mas não consigo verificar o canal de atendimento. "
            "Avise a equipe para revisar o caso.",
            ephemeral=True,
        )
        return True
    except discord.HTTPException:
        LOGGER.exception(
            "Falha ao verificar atendimento anterior (servidor %s, membro %s).",
            guild.id,
            member_id,
        )
        await interaction.response.send_message(
            "Não consegui verificar sua solicitação anterior. Tente novamente ou avise a equipe.",
            ephemeral=True,
        )
        return True

    case_embed = case_message.embeds[0] if case_message.embeds else None
    has_friend_confirmation = (
        case_embed is not None
        and case_embed.title == "🕐 Atendimento de liberação de WL"
        and discord.utils.get(case_embed.fields, name="Amizade solicitada para") is not None
    )
    if has_friend_confirmation:
        await interaction.response.edit_message(
            content="Sua solicitação já foi enviada à staff. Aguarde o atendimento.",
            embed=None,
            view=None,
        )
        return True

    if case_embed is not None and case_embed.title == "🕐 Atendimento de liberação de WL":
        obsolete_embed = discord.Embed(
            title="⚠️ Atendimento antigo cancelado",
            description=(
                "Este atendimento foi criado antes da etapa de amizade no Roblox. "
                "O membro deve concluir o fluxo atualizado para abrir um novo caso."
            ),
            color=config["color"],
        )
        for field in case_embed.fields:
            obsolete_embed.add_field(name=field.name, value=field.value, inline=field.inline)
        try:
            await case_message.edit(
                content="Atendimento antigo cancelado; aguarde uma nova solicitação do membro.",
                embed=obsolete_embed,
                view=None,
            )
        except discord.NotFound:
            pass
        except discord.HTTPException:
            LOGGER.exception(
                "Não foi possível encerrar atendimento WL antigo (servidor %s, mensagem %s).",
                guild.id,
                message_id,
            )
            await interaction.response.send_message(
                "Encontrei um atendimento antigo que não consegui atualizar. Avise a equipe antes de continuar.",
                ephemeral=True,
            )
            return True

    config["pending_requests"].pop(request_key, None)
    try:
        save_data()
    except OSError:
        LOGGER.exception("Não foi possível limpar atendimento WL antigo (servidor %s).", guild.id)
    return False


class FriendUsernameSelect(discord.ui.Select):
    def __init__(self, request_view: "FriendRequestView", config: dict):
        start = request_view.page * FRIEND_USERNAMES_PER_PAGE
        usernames = config["roblox_friend_users"][start:start + FRIEND_USERNAMES_PER_PAGE]
        options = [
            discord.SelectOption(
                label=username,
                value=username,
                default=request_view.selected_username == username,
            )
            for username in usernames
        ]
        super().__init__(
            placeholder="Escolha o moderador que você adicionou",
            min_values=1,
            max_values=1,
            options=options,
            row=0,
        )
        self.request_view = request_view

    async def callback(self, interaction: discord.Interaction):
        self.request_view.selected_username = self.values[0]
        config = get_guild_config(self.request_view.guild_id)
        await interaction.response.edit_message(
            content=(
                f"Moderador selecionado: **{self.request_view.selected_username}**. "
                "Envie a solicitação de amizade no Roblox e depois clique em **Já solicitei**."
            ),
            embed=friend_usernames_embed(
                config,
                self.request_view.nick,
                self.request_view.page,
            ),
            view=self.request_view,
        )


class FriendRequestView(discord.ui.View):
    def __init__(self, guild_id: int, member_id: int, nick: str):
        super().__init__(timeout=900)
        self.guild_id = guild_id
        self.member_id = member_id
        self.nick = nick
        self.page = 0
        self.selected_username: str | None = None
        config = get_guild_config(guild_id)
        page_count = max(
            1,
            (len(config["roblox_friend_users"]) + FRIEND_USERNAMES_PER_PAGE - 1)
            // FRIEND_USERNAMES_PER_PAGE,
        )
        self.previous_page.disabled = page_count <= 1
        self.next_page.disabled = page_count <= 1
        self.username_select = FriendUsernameSelect(self, config)
        self.add_item(self.username_select)

    def refresh_username_select(self, config: dict):
        self.remove_item(self.username_select)
        self.username_select = FriendUsernameSelect(self, config)
        self.add_item(self.username_select)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.member_id and interaction.guild_id == self.guild_id:
            return True
        await interaction.response.send_message("Este formulário pertence a outro membro.", ephemeral=True)
        return False

    @discord.ui.button(label="Página anterior", style=discord.ButtonStyle.secondary, row=1)
    async def previous_page(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page = max(0, self.page - 1)
        config = get_guild_config(self.guild_id)
        self.refresh_username_select(config)
        self.previous_page.disabled = self.page == 0
        self.next_page.disabled = (
            self.page + 1
            >= max(1, (len(config["roblox_friend_users"]) + FRIEND_USERNAMES_PER_PAGE - 1)
                   // FRIEND_USERNAMES_PER_PAGE)
        )
        await interaction.response.edit_message(
            embed=friend_usernames_embed(config, self.nick, self.page),
            view=self,
        )

    @discord.ui.button(label="Já solicitei", style=discord.ButtonStyle.success, emoji="✅", row=1)
    async def confirm_friend_request(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.selected_username is None:
            await interaction.response.send_message(
                "Selecione o moderador para quem você enviou o pedido de amizade.",
                ephemeral=True,
            )
            return
        await submit_friend_request(
            interaction,
            self.guild_id,
            self.member_id,
            self.nick,
            self.selected_username,
        )

    @discord.ui.button(label="Próxima página", style=discord.ButtonStyle.secondary, row=1)
    async def next_page(self, interaction: discord.Interaction, button: discord.ui.Button):
        config = get_guild_config(self.guild_id)
        page_count = max(1, (len(config["roblox_friend_users"]) + FRIEND_USERNAMES_PER_PAGE - 1)
                         // FRIEND_USERNAMES_PER_PAGE)
        self.page = min(page_count - 1, self.page + 1)
        self.refresh_username_select(config)
        self.previous_page.disabled = self.page == 0
        self.next_page.disabled = self.page >= page_count - 1
        await interaction.response.edit_message(
            embed=friend_usernames_embed(config, self.nick, self.page),
            view=self,
        )


async def submit_friend_request(
    interaction: discord.Interaction,
    guild_id: int,
    member_id: int,
    nick: str,
    friend_username: str,
) -> None:
    guild = interaction.guild
    if guild is None or guild.id != guild_id or not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message("A solicitação só pode ser confirmada no servidor.", ephemeral=True)
        return

    config = get_guild_config(guild_id)
    role = guild.get_role(config["role_id"]) if config["role_id"] else None
    staff_role = guild.get_role(config["staff_role_id"]) if config["staff_role_id"] else None
    channel = guild.get_channel(config["results_channel_id"]) if config["results_channel_id"] else None
    if (
        role is None
        or staff_role is None
        or not isinstance(channel, discord.TextChannel)
        or not config["roblox_friend_users"]
    ):
        await interaction.response.send_message(
            "A configuração da liberação está incompleta. Avise a equipe do servidor.",
            ephemeral=True,
        )
        return
    if interaction.user.id != member_id:
        await interaction.response.send_message("Este formulário pertence a outro membro.", ephemeral=True)
        return
    configured_username = next(
        (
            username
            for username in config["roblox_friend_users"]
            if username.casefold() == friend_username.casefold()
        ),
        None,
    )
    if configured_username is None:
        await interaction.response.send_message(
            "Esse moderador não está mais na configuração. Reinicie a solicitação.",
            ephemeral=True,
        )
        return
    if role in interaction.user.roles:
        await interaction.response.edit_message(
            content="Você já concluiu sua liberação.",
            embed=None,
            view=None,
        )
        return
    request_key = str(member_id)
    if request_key in config["pending_requests"]:
        await interaction.response.edit_message(
            content="Sua solicitação já foi enviada à staff. Aguarde o atendimento.",
            embed=None,
            view=None,
        )
        return

    bot_member = guild.me
    if bot_member is None:
        await interaction.response.send_message(
            "Não foi possível verificar as permissões do bot. Avise a equipe do servidor.",
            ephemeral=True,
        )
        return
    channel_permissions = channel.permissions_for(bot_member)
    if not channel_permissions.send_messages or not channel_permissions.embed_links:
        await interaction.response.send_message(
            "O bot não pode enviar o atendimento no canal configurado. Avise a equipe do servidor.",
            ephemeral=True,
        )
        return
    if not staff_role.mentionable and not channel_permissions.mention_everyone:
        await interaction.response.send_message(
            "Não consigo mencionar o cargo de staff. Ative 'Mencionável' no cargo ou permita menções ao bot.",
            ephemeral=True,
        )
        return

    await interaction.response.defer()
    case_embed = discord.Embed(
        title="🕐 Atendimento de liberação de WL",
        description=(
            "O membro confirmou que solicitou amizade a um moderador. "
            "Adicione-o ao servidor do jogo e, depois, clique em **Concluir liberação**."
        ),
        color=config["color"],
        timestamp=discord.utils.utcnow(),
    )
    case_embed.add_field(name="Nick no Roblox", value=nick, inline=True)
    case_embed.add_field(name="Membro no Discord", value=interaction.user.mention, inline=True)
    case_embed.add_field(name="Amizade solicitada para", value=f"`{configured_username}`", inline=False)
    case_embed.add_field(name="ID do Discord", value=str(member_id), inline=False)
    config["pending_requests"][request_key] = {"nick": nick, "status": "sending"}
    try:
        case_message = await channel.send(
            content=staff_role.mention,
            embed=case_embed,
            view=WLStaffCaseView(),
            allowed_mentions=discord.AllowedMentions(
                roles=[staff_role],
                users=False,
                everyone=False,
            ),
        )
    except discord.Forbidden:
        config["pending_requests"].pop(request_key, None)
        await interaction.edit_original_response(
            content="O Discord não permitiu enviar o atendimento à staff. Avise um administrador.",
            embed=None,
            view=None,
        )
        return
    except discord.HTTPException:
        config["pending_requests"].pop(request_key, None)
        LOGGER.exception("Falha ao criar atendimento de WL (servidor %s, membro %s).", guild_id, member_id)
        await interaction.edit_original_response(
            content="Não foi possível enviar o atendimento à staff. Tente novamente ou avise a equipe.",
            embed=None,
            view=None,
        )
        return
    LOGGER.info(
        "Atendimento de WL enviado (servidor %s, canal %s, mensagem %s, membro %s, amizade Roblox %s).",
        guild_id,
        channel.id,
        case_message.id,
        member_id,
        configured_username,
    )

    config["pending_requests"][request_key] = {
        "nick": nick,
        "channel_id": channel.id,
        "message_id": case_message.id,
    }
    try:
        save_data()
    except OSError:
        LOGGER.exception(
            "Atendimento enviado, mas não foi possível salvar a solicitação (servidor %s, membro %s).",
            guild_id,
            member_id,
        )

    await interaction.edit_original_response(
        content=(
            f"Sua solicitação foi enviada no canal {channel.mention} e a staff foi avisada. "
            "Aguarde até que um membro da equipe "
            "adicione você ao servidor do jogo e conclua sua liberação."
        ),
        embed=None,
        view=None,
    )


class WLStaffCaseView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Concluir liberação",
        style=discord.ButtonStyle.success,
        emoji="✅",
        custom_id="wl:concluir",
    )
    async def complete(self, interaction: discord.Interaction, button: discord.ui.Button):
        guild = interaction.guild
        if guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message(
                "Esta ação só pode ser usada pela staff dentro do servidor.",
                ephemeral=True,
            )
            return
        config = get_guild_config(guild.id)
        staff_role = guild.get_role(config["staff_role_id"]) if config["staff_role_id"] else None
        if staff_role is None or staff_role not in interaction.user.roles:
            await interaction.response.send_message(
                "Somente membros com o cargo de staff configurado podem concluir este atendimento.",
                ephemeral=True,
            )
            return
        if interaction.message is None or not interaction.message.embeds:
            await interaction.response.send_message("Não encontrei os dados deste atendimento.", ephemeral=True)
            return

        case_embed = interaction.message.embeds[0]
        if case_embed.title != "🕐 Atendimento de liberação de WL":
            await interaction.response.send_message("Este atendimento já foi concluído ou é inválido.", ephemeral=True)
            return
        member_id_field = discord.utils.get(case_embed.fields, name="ID do Discord")
        if member_id_field is None or not member_id_field.value.isdecimal():
            await interaction.response.send_message("O atendimento não contém um ID de membro válido.", ephemeral=True)
            return
        member_id = int(member_id_field.value)
        pending_request = config["pending_requests"].get(str(member_id))
        if pending_request and pending_request.get("message_id") != interaction.message.id:
            await interaction.response.send_message("Este atendimento não corresponde à solicitação atual.", ephemeral=True)
            return

        role = guild.get_role(config["role_id"]) if config["role_id"] else None
        if role is None:
            await interaction.response.send_message(
                "O cargo de liberação não está configurado. Avise um administrador.",
                ephemeral=True,
            )
            return
        bot_member = guild.me
        if bot_member is None or not bot_member.guild_permissions.manage_roles or role >= bot_member.top_role:
            await interaction.response.send_message(
                "O bot não pode atribuir o cargo de liberação. Avise um administrador.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            member = guild.get_member(member_id) or await guild.fetch_member(member_id)
        except discord.NotFound:
            await interaction.followup.send(
                "O membro não está mais neste servidor. O atendimento permanece aberto.",
                ephemeral=True,
            )
            return
        except (discord.Forbidden, discord.HTTPException):
            LOGGER.exception(
                "Falha ao localizar membro do atendimento de WL (servidor %s, membro %s).",
                guild.id,
                member_id,
            )
            await interaction.followup.send(
                "Não foi possível localizar o membro. Tente novamente.",
                ephemeral=True,
            )
            return

        if role not in member.roles:
            try:
                await member.add_roles(role, reason=f"Atendimento de WL concluído por {interaction.user}")
            except discord.Forbidden:
                await interaction.followup.send(
                    "O Discord não permitiu atribuir o cargo. Verifique as permissões e a hierarquia do bot.",
                    ephemeral=True,
                )
                return
            except discord.HTTPException:
                LOGGER.exception(
                    "Falha ao concluir liberação de WL (servidor %s, membro %s).",
                    guild.id,
                    member_id,
                )
                await interaction.followup.send(
                    "Não foi possível atribuir o cargo. Tente novamente.",
                    ephemeral=True,
                )
                return

        completed_embed = discord.Embed(
            title="✅ Liberação concluída",
            color=config["color"],
            timestamp=discord.utils.utcnow(),
        )
        for field in case_embed.fields:
            completed_embed.add_field(name=field.name, value=field.value, inline=field.inline)
        completed_embed.set_footer(text=f"Concluída por {interaction.user}")
        try:
            await interaction.message.edit(embed=completed_embed, view=None)
        except discord.HTTPException:
            LOGGER.exception(
                "Cargo atribuído, mas não foi possível atualizar o atendimento (servidor %s, membro %s).",
                guild.id,
                member_id,
            )
            await interaction.followup.send(
                f"Cargo {role.mention} atribuído, mas não foi possível fechar a mensagem do atendimento.",
                ephemeral=True,
            )
            return

        dm_embed = discord.Embed(
            title="✅ Liberação da WL concluída",
            description=(
                "Sua liberação da whitelist foi concluída. "
                "Você já pode entrar nos servidores do jogo. Seja bem-vindo!"
            ),
            color=config["color"],
            timestamp=discord.utils.utcnow(),
        )
        dm_sent = True
        try:
            await member.send(embed=dm_embed)
        except discord.Forbidden:
            dm_sent = False
            LOGGER.info(
                "Liberação concluída, mas o membro não aceita mensagens privadas (servidor %s, membro %s).",
                guild.id,
                member_id,
            )
        except discord.HTTPException:
            dm_sent = False
            LOGGER.exception(
                "Liberação concluída, mas falhou o envio da mensagem privada (servidor %s, membro %s).",
                guild.id,
                member_id,
            )

        config["pending_requests"].pop(str(member_id), None)
        try:
            save_data()
        except OSError:
            LOGGER.exception(
                "Atendimento concluído, mas não foi possível salvar a configuração (servidor %s, membro %s).",
                guild.id,
                member_id,
            )
        staff_result = f"Liberação concluída para {member.mention}."
        if dm_sent:
            staff_result += " Enviei a confirmação por mensagem privada."
        else:
            staff_result += " Não consegui enviar a DM; o membro pode estar com as mensagens privadas bloqueadas."
        await interaction.followup.send(
            staff_result,
            ephemeral=True,
        )


def setup(bot, only_bot_owner):
    bot.add_view(WLPanelView())
    bot.add_view(WLStaffCaseView())

    @bot.tree.command(
        name="wl",
        description="Configura e publica o painel de liberação de WL",
    )
    @app_commands.check(only_bot_owner)
    async def wl(interaction: discord.Interaction):
        await show_config(interaction)

    return wl
