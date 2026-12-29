import asyncio
import os
import json
import logging
import re
from importlib import import_module

import discord
from discord import app_commands
from discord.ext import commands

from ticket import CloseTicketView, PANELS, PanelManagerView, TicketView, setup as setup_ticket

intents = discord.Intents.default()
intents.members = True
intents.message_content = True

bot = commands.Bot(
    command_prefix="!",
    intents=intents
)

SYNC_COMMANDS = None
GLOBAL_COMMANDS_CLEARED = False
SYNCED_GUILDS = set()
COMMAND_SYNC_LOCK = asyncio.Lock()
PERSISTENT_VIEWS_REGISTERED = False
LOGGER = logging.getLogger(__name__)


async def register_persistent_views():
    global PERSISTENT_VIEWS_REGISTERED
    if PERSISTENT_VIEWS_REGISTERED:
        return

    for panel_id in PANELS:
        bot.add_view(TicketView(panel_id))
    bot.add_view(CloseTicketView())
    bot.add_view(DynamicResultView())
    from roleta import RouletteView, get_guild_config, refresh_panel
    bot.add_view(RouletteView())
    for guild in bot.guilds:
        config = get_guild_config(guild.id)
        if config.get("channel_id") and config.get("message_id"):
            restored = await refresh_panel(guild, config)
            if not restored:
                print(
                    f"Não foi possível restaurar os botões do painel da roleta "
                    f"no servidor {guild.name}."
                )
    from intermédio_coins import register_persistent_views as register_middleman_views
    await register_middleman_views(bot)
    PERSISTENT_VIEWS_REGISTERED = True

DYNAMICS_FILE = "dynamics.json"
DYNAMIC_CONFIGS_FILE = "admin_abuzze_configs.json"


def load_dynamics():
    if not os.path.exists(DYNAMICS_FILE):
        return {}
    try:
        with open(DYNAMICS_FILE, "r", encoding="utf-8") as file:
            return json.load(file)
    except (json.JSONDecodeError, OSError):
        return {}


def save_dynamics(dynamics):
    with open(DYNAMICS_FILE, "w", encoding="utf-8") as file:
        json.dump(dynamics, file, ensure_ascii=False, indent=2)


def load_dynamic_configs():
    if not os.path.exists(DYNAMIC_CONFIGS_FILE):
        return {}
    try:
        with open(DYNAMIC_CONFIGS_FILE, "r", encoding="utf-8") as file:
            return json.load(file)
    except (json.JSONDecodeError, OSError):
        return {}


def save_dynamic_configs(configs):
    with open(DYNAMIC_CONFIGS_FILE, "w", encoding="utf-8") as file:
        json.dump(configs, file, ensure_ascii=False, indent=2)


DYNAMICS = load_dynamics()
DYNAMIC_CONFIGS = load_dynamic_configs()
DYNAMIC_DRAFTS = {}


async def only_bot_owner(interaction: discord.Interaction) -> bool:
    if interaction.guild is not None and isinstance(interaction.user, discord.Member):
        member = interaction.user
        if (
            member.id == interaction.guild.owner_id
            or member.guild_permissions.manage_channels
        ):
            return True
    return await bot.is_owner(interaction.user)


async def only_admin_abuzze_staff(interaction: discord.Interaction) -> bool:
    if await bot.is_owner(interaction.user):
        return True
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        return False
    member = interaction.user
    if (
        member.id == interaction.guild.owner_id
        or member.guild_permissions.administrator
        or member.guild_permissions.manage_guild
        or member.guild_permissions.manage_roles
    ):
        return True
    return any(role.id == 1517923254961180812 for role in member.roles)


@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    if (
        isinstance(error, app_commands.CommandInvokeError)
        and isinstance(error.original, discord.HTTPException)
        and error.original.code == 40060
    ):
        command_name = interaction.command.name if interaction.command else "desconhecido"
        LOGGER.warning(
            "A interação do comando /%s já foi respondida por outra instância "
            "do bot (interação %s, servidor %s).",
            command_name,
            interaction.id,
            interaction.guild_id,
        )
        return

    if (
        isinstance(error, app_commands.CommandInvokeError)
        and isinstance(error.original, discord.NotFound)
        and error.original.code == 10062
    ):
        command_name = interaction.command.name if interaction.command else "desconhecido"
        LOGGER.warning(
            "Interação do comando /%s expirou antes da resposta do bot.",
            command_name
        )
        return

    async def send_error_response(content: str) -> None:
        try:
            if interaction.response.is_done():
                await interaction.followup.send(content, ephemeral=True)
            else:
                await interaction.response.send_message(content, ephemeral=True)
        except discord.HTTPException as response_error:
            if response_error.code in (40060, 10062):
                LOGGER.warning(
                    "Não foi possível responder ao erro do comando /%s "
                    "(código Discord %s, interação %s).",
                    interaction.command.name if interaction.command else "desconhecido",
                    response_error.code,
                    interaction.id,
                )
                return
            raise

    if isinstance(error, app_commands.CommandNotFound):
        if interaction.guild is not None:
            LOGGER.warning(
                "Comando /%s não encontrado na árvore local do servidor %s; "
                "ressincronizando comandos do servidor.",
                error.name,
                interaction.guild.id,
            )
            try:
                await interaction.response.defer(ephemeral=True)
            except discord.HTTPException as response_error:
                if response_error.code in (40060, 10062):
                    LOGGER.warning(
                        "Não foi possível confirmar a interação do comando /%s "
                        "(código Discord %s, interação %s).",
                        error.name,
                        response_error.code,
                        interaction.id,
                    )
                    return
                raise

            try:
                await sync_guild_commands(interaction.guild)
            except discord.HTTPException:
                LOGGER.exception(
                    "Falha ao ressincronizar comandos do servidor %s.",
                    interaction.guild.id,
                )
                await interaction.followup.send(
                    "Não foi possível atualizar a lista de comandos. Tente novamente mais tarde.",
                    ephemeral=True,
                )
                return
            message = (
                "A lista de comandos deste servidor foi atualizada. "
                "Aguarde alguns segundos e tente novamente."
            )
            await interaction.followup.send(message, ephemeral=True)
            return
        else:
            message = "Este comando não está disponível aqui."
        await send_error_response(message)
        return
    if isinstance(error, app_commands.CheckFailure):
        message = "Você não tem permissão para usar este comando."
        await send_error_response(message)
        return
    raise error


async def _clear_global_application_commands() -> None:
    global GLOBAL_COMMANDS_CLEARED
    if GLOBAL_COMMANDS_CLEARED:
        return
    bot.tree.clear_commands(guild=None)
    await bot.tree.sync()
    GLOBAL_COMMANDS_CLEARED = True


async def clear_global_application_commands() -> None:
    async with COMMAND_SYNC_LOCK:
        await _clear_global_application_commands()


async def sync_application_commands() -> list[app_commands.Command]:
    global SYNC_COMMANDS
    async with COMMAND_SYNC_LOCK:
        if SYNC_COMMANDS is None:
            SYNC_COMMANDS = bot.tree.get_commands()

        await _clear_global_application_commands()

        for guild in bot.guilds:
            if guild.id not in SYNCED_GUILDS:
                await _sync_guild_commands(guild)

        return SYNC_COMMANDS


async def _sync_guild_commands(guild: discord.Guild) -> None:
    global SYNC_COMMANDS
    if SYNC_COMMANDS is None:
        SYNC_COMMANDS = bot.tree.get_commands()
    bot.tree.clear_commands(guild=guild)
    for command in SYNC_COMMANDS:
        bot.tree.add_command(command, guild=guild, override=True)
    await bot.tree.sync(guild=guild)
    SYNCED_GUILDS.add(guild.id)


async def sync_guild_commands(guild: discord.Guild) -> None:
    global SYNC_COMMANDS
    async with COMMAND_SYNC_LOCK:
        if SYNC_COMMANDS is None:
            SYNC_COMMANDS = bot.tree.get_commands()
        await _clear_global_application_commands()
        await _sync_guild_commands(guild)


def application_command_paths(commands, parent=""):
    paths = []
    for command in commands:
        command_path = f"{parent} {command.name}".strip()
        if isinstance(command, app_commands.Group):
            paths.extend(application_command_paths(command.commands, command_path))
        else:
            paths.append(f"/{command_path}")
    return paths


@bot.event
async def on_ready():
    if bot.owner_id is None and not bot.owner_ids and bot.user is not None:
        await bot.is_owner(bot.user)
    commands = await sync_application_commands()
    command_names = ", ".join(application_command_paths(commands))
    print(f"Bot conectado como {bot.user}")
    print(f"Comandos prontos: {command_names}")
    await register_persistent_views()


@bot.event
async def on_guild_join(guild: discord.Guild):
    await sync_guild_commands(guild)
    print(f"Comandos sincronizados no servidor: {guild.name}")


def reaction_key(emoji):
    return str(emoji)


def parse_dynamic_emoji(value):
    emoji_text = value.strip()
    custom_match = re.fullmatch(r"<(a?):([a-zA-Z0-9_]+):(\d+)>", emoji_text)
    if custom_match:
        animated, name, emoji_id = custom_match.groups()
        return discord.PartialEmoji(
            name=name,
            id=int(emoji_id),
            animated=bool(animated)
        )
    if not emoji_text or "<" in emoji_text or ">" in emoji_text:
        return None
    return emoji_text


def parse_role_id(value):
    text = str(value).strip()
    if not text:
        return None
    mention_match = re.search(r"<@&(\d+)>|<@(\d+)>|^(\d+)$", text)
    if mention_match:
        for group in mention_match.groups():
            if group and group.isdigit():
                return int(group)
    if text.isdigit():
        return int(text)
    return None


@bot.event
async def on_raw_reaction_add(payload: discord.RawReactionActionEvent):
    if payload.user_id == bot.user.id or payload.guild_id is None:
        return

    dynamic = DYNAMICS.get(str(payload.message_id))
    if dynamic is None or reaction_key(payload.emoji) != dynamic["winning_emoji"]:
        return
    if dynamic["guild_id"] != payload.guild_id or dynamic["channel_id"] != payload.channel_id:
        return

    guild = bot.get_guild(payload.guild_id)
    if guild is None:
        return
    member = payload.member or guild.get_member(payload.user_id)
    if member is None:
        return

    is_staff = (
        payload.user_id == dynamic["creator_id"]
        or member.id == guild.owner_id
        or member.guild_permissions.administrator
        or member.guild_permissions.manage_guild
        or member.guild_permissions.manage_roles
        or any(role.id == 1517923254961180812 for role in member.roles)
    )

    if not dynamic["started"]:
        if not is_staff:
            return
        dynamic["started"] = True
        save_dynamics(DYNAMICS)
        return

    if dynamic["closed"] or is_staff:
        return
    if payload.user_id in dynamic["winner_ids"]:
        return
    if len(dynamic["winner_ids"]) >= dynamic["winner_limit"]:
        return

    dynamic["winner_ids"].append(payload.user_id)
    save_dynamics(DYNAMICS)


def dynamic_draft_key(interaction):
    return f"{interaction.guild.id}:{interaction.user.id}"


def dynamic_config_embed(draft):
    embed = discord.Embed(
        title=draft["title"],
        description=draft["description"],
        color=int(draft["color"], 16)
    )
    embed.add_field(name="Vencedores", value=f"Os {draft['winner_limit']} primeiros membros que reagirem", inline=False)
    embed.add_field(name="Emoji premiado", value="Configurado em privado", inline=False)
    if draft["image_url"]:
        embed.set_image(url=draft["image_url"])
    return embed


class DynamicConfigModal(discord.ui.Modal, title="Configurar Admin-Abuzze"):
    title_input = discord.ui.TextInput(label="Título da embed", max_length=256)
    description_input = discord.ui.TextInput(
        label="Texto do Admin-Abuzze",
        style=discord.TextStyle.paragraph,
        max_length=4000
    )
    emoji_input = discord.ui.TextInput(
        label="Emoji premiado (privado)",
        placeholder="🎁 ou <:premio:123456789>",
        max_length=100
    )
    winners_input = discord.ui.TextInput(
        label="Quantidade de vencedores (1 a 20)",
        max_length=2
    )
    role_input = discord.ui.TextInput(
        label="Cargo sorteado (ID ou menção)",
        placeholder="@Cargo ou 1234567890",
        max_length=100
    )

    def __init__(self, draft):
        super().__init__()
        self.title_input.default = draft["title"]
        self.description_input.default = draft["description"]
        self.emoji_input.default = draft["emoji"]
        self.winners_input.default = str(draft["winner_limit"])
        self.role_input.default = str(draft.get("role_id", ""))

    async def on_submit(self, interaction: discord.Interaction):
        reaction_emoji = parse_dynamic_emoji(str(self.emoji_input.value))
        role_id = parse_role_id(self.role_input.value)
        try:
            winner_limit = int(str(self.winners_input.value).strip())
        except ValueError:
            winner_limit = 0
        if reaction_emoji is None or not 1 <= winner_limit <= 20:
            await interaction.response.send_message(
                "Confira o emoji e informe de 1 a 20 vencedores.",
                ephemeral=True
            )
            return

        if role_id is not None:
            guild_role = interaction.guild.get_role(role_id)
            if guild_role is None:
                await interaction.response.send_message(
                    "Cargo sorteado não encontrado neste servidor. Confira o ID ou a menção do cargo.",
                    ephemeral=True
                )
                return

        draft = DYNAMIC_DRAFTS[dynamic_draft_key(interaction)]
        draft.update({
            "title": str(self.title_input.value).strip() or "Admin-Abuzze",
            "description": str(self.description_input.value).strip(),
            "emoji": str(self.emoji_input.value).strip(),
            "winning_emoji": reaction_key(reaction_emoji),
            "winner_limit": winner_limit,
            "role_id": role_id,
        })
        await interaction.response.send_message(
            embed=dynamic_config_embed(draft),
            view=DynamicConfigView(),
            content="Configuração do Admin-Abuzze salva. Agora defina o anúncio do vencedor e a imagem se quiser.",
            ephemeral=True
        )


class DynamicAnnouncementModal(discord.ui.Modal, title="Configurar anúncio do vencedor"):
    title_input = discord.ui.TextInput(label="Título do anúncio", max_length=256)
    description_input = discord.ui.TextInput(
        label="Texto do anúncio",
        style=discord.TextStyle.paragraph,
        placeholder="Parabéns {winners}! Você ganhou o cargo {role}!",
        max_length=4000
    )
    color_input = discord.ui.TextInput(
        label="Cor hexadecimal sem #",
        placeholder="5865F2",
        max_length=6
    )

    def __init__(self, draft):
        super().__init__()
        self.title_input.default = draft.get("announcement_title", "Resultado do Admin-Abuzze")
        self.description_input.default = draft.get(
            "announcement_description",
            "Parabéns {winners}! Você ganhou o cargo {role}!"
        )
        self.color_input.default = draft.get("announcement_color", draft.get("color", "5865F2"))

    async def on_submit(self, interaction: discord.Interaction):
        color = str(self.color_input.value).strip().lstrip("#")
        if len(color) != 6 or not re.fullmatch(r"[0-9a-fA-F]{6}", color):
            await interaction.response.send_message(
                "A cor deve ser hexadecimal com 6 caracteres, como 5865F2.",
                ephemeral=True
            )
            return

        draft = DYNAMIC_DRAFTS[dynamic_draft_key(interaction)]
        draft.update({
            "announcement_title": str(self.title_input.value).strip() or "Resultado do Admin-Abuzze",
            "announcement_description": str(self.description_input.value).strip() or "Parabéns {winners}! Você ganhou o cargo {role}!",
            "announcement_color": color.upper(),
        })
        await interaction.response.send_message(
            content="Anúncio do vencedor salvo com sucesso.",
            ephemeral=True
        )


class DynamicSortImageModal(discord.ui.Modal, title="Imagem da embed do sorteio"):
    image_input = discord.ui.TextInput(
        label="URL da imagem",
        placeholder="https://exemplo.com/imagem.png",
        max_length=2000
    )

    def __init__(self, draft):
        super().__init__()
        self.image_input.default = draft.get("image_url", "")

    async def on_submit(self, interaction: discord.Interaction):
        draft = DYNAMIC_DRAFTS[dynamic_draft_key(interaction)]
        draft["image_url"] = str(self.image_input.value).strip()
        await interaction.response.send_message(
            content="Imagem da embed do sorteio salva com sucesso.",
            ephemeral=True
        )


class DynamicAnnouncementImageModal(discord.ui.Modal, title="Imagem da embed do anúncio"):
    image_input = discord.ui.TextInput(
        label="URL da imagem",
        placeholder="https://exemplo.com/anuncio.png",
        max_length=2000
    )

    def __init__(self, draft):
        super().__init__()
        self.image_input.default = draft.get("announcement_image_url", "")

    async def on_submit(self, interaction: discord.Interaction):
        draft = DYNAMIC_DRAFTS[dynamic_draft_key(interaction)]
        draft["announcement_image_url"] = str(self.image_input.value).strip()
        await interaction.response.send_message(
            content="Imagem da embed do anúncio salva com sucesso.",
            ephemeral=True
        )


class DynamicConfigView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=300)
        self.add_item(DynamicSetupButton())
        self.add_item(DynamicAnnouncementButton())
        self.add_item(DynamicSortImageButton())
        self.add_item(DynamicAnnouncementImageButton())
        self.add_item(DynamicSaveButton())
        self.add_item(DynamicLoadButton())
        self.add_item(DynamicPublishButton())


class DynamicSetupButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Configurar Admin-Abuzze", style=discord.ButtonStyle.primary, emoji="⚙️")

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(
            DynamicConfigModal(DYNAMIC_DRAFTS[dynamic_draft_key(interaction)])
        )


class DynamicAnnouncementButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Configurar anúncio", style=discord.ButtonStyle.secondary, emoji="📣")

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(
            DynamicAnnouncementModal(DYNAMIC_DRAFTS[dynamic_draft_key(interaction)])
        )


class DynamicSortImageButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Imagem do sorteio", style=discord.ButtonStyle.secondary, emoji="🖼️")

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(
            DynamicSortImageModal(DYNAMIC_DRAFTS[dynamic_draft_key(interaction)])
        )


class DynamicAnnouncementImageButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Imagem do anúncio", style=discord.ButtonStyle.secondary, emoji="🖼️")

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(
            DynamicAnnouncementImageModal(DYNAMIC_DRAFTS[dynamic_draft_key(interaction)])
        )


class DynamicSaveModal(discord.ui.Modal, title="Salvar configuração"):
    config_name = discord.ui.TextInput(
        label="Nome da configuração",
        placeholder="Exemplo: Sorteio semanal",
        max_length=80
    )

    def __init__(self, draft_key):
        super().__init__()
        self.draft_key = draft_key

    async def on_submit(self, interaction: discord.Interaction):
        name = str(self.config_name.value).strip() or "Configuração sem nome"
        guild_configs = DYNAMIC_CONFIGS.setdefault(str(interaction.guild.id), {})
        guild_configs[name] = dict(DYNAMIC_DRAFTS[self.draft_key])
        save_dynamic_configs(DYNAMIC_CONFIGS)
        await interaction.response.send_message(
            f"Configuração **{name}** salva e pronta para reutilização.",
            ephemeral=True
        )


class DynamicSaveButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Salvar configuração", style=discord.ButtonStyle.secondary, emoji="💾")

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(
            DynamicSaveModal(dynamic_draft_key(interaction))
        )


class DynamicLoadSelect(discord.ui.Select):
    def __init__(self, guild_id):
        self.guild_id = str(guild_id)
        configs = DYNAMIC_CONFIGS.get(self.guild_id, {})
        options = [
            discord.SelectOption(label=name[:100], value=name[:100])
            for name in list(configs)[:25]
        ]
        if not options:
            options = [discord.SelectOption(label="Nenhuma configuração salva", value="none")]
        super().__init__(placeholder="Escolha uma configuração salva...", options=options)

    async def callback(self, interaction: discord.Interaction):
        if self.values[0] == "none":
            await interaction.response.send_message("Ainda não há configurações salvas.", ephemeral=True)
            return
        config = DYNAMIC_CONFIGS[self.guild_id][self.values[0]]
        DYNAMIC_DRAFTS[dynamic_draft_key(interaction)] = dict(config)
        await interaction.response.send_message(
            f"Configuração **{self.values[0]}** carregada. Você pode enviar ou editar o painel.",
            embed=dynamic_config_embed(config),
            view=DynamicConfigView(),
            ephemeral=True
        )


class DynamicLoadView(discord.ui.View):
    def __init__(self, guild_id):
        super().__init__(timeout=180)
        self.add_item(DynamicLoadSelect(guild_id))


class DynamicLoadButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Carregar configuração", style=discord.ButtonStyle.secondary, emoji="📂")

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_message(
            "Escolha uma configuração salva:",
            view=DynamicLoadView(interaction.guild.id),
            ephemeral=True
        )


class DynamicChannelSelect(discord.ui.ChannelSelect):
    def __init__(self, draft_key):
        self.draft_key = draft_key
        super().__init__(
            placeholder="Escolha o canal onde o painel será enviado...",
            channel_types=[discord.ChannelType.text],
            min_values=1,
            max_values=1
        )

    async def callback(self, interaction: discord.Interaction):
        channel = self.values[0]
        await interaction.response.edit_message(
            content=f"Canal escolhido: {channel.mention}. Clique em publicar para confirmar.",
            view=DynamicPublishTargetView(self.draft_key, channel.id)
        )


class DynamicChannelView(discord.ui.View):
    def __init__(self, draft_key):
        super().__init__(timeout=180)
        self.add_item(DynamicChannelSelect(draft_key))


class DynamicPublishTargetButton(discord.ui.Button):
    def __init__(self, draft_key, channel_id):
        super().__init__(label="Publicar neste canal", style=discord.ButtonStyle.success, emoji="📨")
        self.draft_key = draft_key
        self.channel_id = channel_id

    async def callback(self, interaction: discord.Interaction):
        channel = bot.get_channel(self.channel_id)
        draft = DYNAMIC_DRAFTS.get(self.draft_key)
        if not isinstance(channel, discord.TextChannel) or draft is None:
            await interaction.response.send_message("Canal ou configuração indisponível.", ephemeral=True)
            return
        await publish_dynamic(interaction, draft, channel)


class DynamicPublishTargetView(discord.ui.View):
    def __init__(self, draft_key, channel_id):
        super().__init__(timeout=180)
        self.add_item(DynamicPublishTargetButton(draft_key, channel_id))


async def publish_dynamic(interaction, draft, channel):
    await interaction.response.defer(ephemeral=True)
    embed = discord.Embed(
        title=draft["title"],
        description=(
            f"{draft['description']}\n\n"
            f"🏆 Ganharão os **{draft['winner_limit']} primeiros membros que reagirem**."
        ),
        color=int(draft["color"], 16) if isinstance(draft.get("color"), str) else 0x5865F2
    )
    if draft.get("image_url"):
        embed.set_image(url=draft["image_url"])

    view = DynamicResultView()
    message = await channel.send(embed=embed, view=view)
    DYNAMICS[str(message.id)] = {
        "guild_id": interaction.guild.id,
        "channel_id": channel.id,
        "creator_id": interaction.user.id,
        "winning_emoji": draft["winning_emoji"],
        "winner_limit": draft["winner_limit"],
        "winner_ids": [],
        "started": False,
        "closed": False,
        "role_id": draft.get("role_id"),
        "announcement_title": draft.get("announcement_title", "Resultado do Admin-Abuzze"),
        "announcement_description": draft.get("announcement_description", "Parabéns {winners}! Você ganhou o cargo {role}!"),
        "announcement_color": draft.get("announcement_color", draft.get("color", "5865F2")),
        "announcement_image_url": draft.get("announcement_image_url", ""),
        "image_url": draft.get("image_url", "")
    }
    save_dynamics(DYNAMICS)
    await interaction.edit_original_response(content=f"Admin-Abuzze enviado em {channel.mention}: {message.jump_url}")


class DynamicReleaseButton(discord.ui.Button):
    def __init__(self):
        super().__init__(
            label="Liberar resultado",
            style=discord.ButtonStyle.danger,
            emoji="🏆",
            custom_id="dynamic_abuzze:release_result"
        )

    async def callback(self, interaction: discord.Interaction):
        # Apenas quem tem permissão para usar o comando pode liberar o resultado
        if not await only_admin_abuzze_staff(interaction):
            await interaction.response.send_message(
                "Você não tem permissão para liberar o resultado deste Admin-Abuzze. Apenas administradores e membros da equipe autorizada podem fazer isso.",
                ephemeral=True
            )
            return

        dynamic = DYNAMICS.get(str(interaction.message.id))
        if dynamic is None:
            await interaction.response.send_message("Este Admin-Abuzze não foi encontrado no registro.", ephemeral=True)
            return
        if dynamic.get("closed"):
            await interaction.response.send_message("Este resultado já foi liberado.", ephemeral=True)
            return
        if not dynamic.get("winner_ids"):
            await interaction.response.send_message(
                "Ainda não há vencedores registrados para liberar. Aguarde os membros acertarem o emoji premiado após a reação da equipe.",
                ephemeral=True
            )
            return

        winners = [f"<@{user_id}>" for user_id in dynamic["winner_ids"]]
        winner_text = " ".join(winners)
        guild = interaction.guild
        if guild is not None:
            role_id = dynamic.get("role_id")
            if role_id is not None:
                role = guild.get_role(role_id)
                if role is not None:
                    for user_id in dynamic["winner_ids"]:
                        member = guild.get_member(user_id)
                        if member is None:
                            continue
                        try:
                            await member.add_roles(role, reason="Vencedor do Admin-Abuzze")
                        except discord.Forbidden:
                            pass

        announcement_title = dynamic.get("announcement_title", "Resultado do Admin-Abuzze")
        announcement_description = dynamic.get(
            "announcement_description",
            "Parabéns {winners}! Você ganhou o cargo {role}!"
        )
        role_mention = ""
        if guild is not None and dynamic.get("role_id") is not None:
            role = guild.get_role(dynamic["role_id"])
            role_mention = role.mention if role is not None else "cargo sorteado"
        announcement_description = announcement_description.format(
            winners=winner_text,
            role=role_mention,
            winners_count=len(dynamic["winner_ids"])
        )
        announcement_color = int(str(dynamic.get("announcement_color", dynamic.get("color", "5865F2"))).lstrip("#"), 16)

        channel = bot.get_channel(dynamic["channel_id"])
        if isinstance(channel, discord.TextChannel):
            embed = discord.Embed(
                title=announcement_title,
                description=announcement_description,
                color=announcement_color
            )
            embed.add_field(name="Vencedor(es)", value=winner_text, inline=False)
            announcement_image_url = dynamic.get("announcement_image_url") or ""
            if announcement_image_url:
                embed.set_image(url=announcement_image_url)
            await channel.send(embed=embed)

        dynamic["closed"] = True
        save_dynamics(DYNAMICS)

        try:
            await interaction.message.edit(view=None)
        except discord.HTTPException:
            pass

        await interaction.response.send_message("Resultado liberado com sucesso!", ephemeral=True)


class DynamicResultView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(DynamicReleaseButton())


class DynamicPublishButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Enviar Admin-Abuzze", style=discord.ButtonStyle.success, emoji="📨")

    async def callback(self, interaction: discord.Interaction):
        if interaction.guild is None:
            await interaction.response.send_message("Use este painel dentro de um servidor.", ephemeral=True)
            return
        draft = DYNAMIC_DRAFTS.get(dynamic_draft_key(interaction))
        if draft is None or not draft.get("winning_emoji"):
            await interaction.response.send_message("Configure o Admin-Abuzze antes de enviá-lo.", ephemeral=True)
            return
        await interaction.response.send_message(
            "Escolha o canal onde o painel será enviado:",
            view=DynamicChannelView(dynamic_draft_key(interaction)),
            ephemeral=True
        )


# ─── Escolhas de modalidade ───────────────────────────────────────────────────
_MODALIDADE_CHOICES = [
    app_commands.Choice(name="🎁 Reação premiada (membros reagem para ganhar)", value="reacao"),
    app_commands.Choice(name="💾 Carregar configuração salva", value="salvo"),
]


@bot.tree.command(name="admin-abuzze", description="Inicia e configura um evento Admin-Abuzze")
@app_commands.check(only_admin_abuzze_staff)
@app_commands.describe(
    modalidade="Como o evento funcionará",
    cargo="Cargo que os vencedores receberão automaticamente",
    vencedores="Quantidade de vencedores (1 a 20)",
    emoji="Emoji que os membros devem usar para participar (padrão: 🎁)",
    canal="Canal onde o evento será publicado (padrão: canal atual)",
    titulo="Título da embed do evento",
    descricao="Descrição/texto do evento",
    imagem="URL de imagem para a embed do evento",
    config_salva="Nome de uma configuração salva para carregar (use junto com modalidade Salvo)",
)
@app_commands.choices(modalidade=_MODALIDADE_CHOICES)
async def admin_abuzze(
    interaction: discord.Interaction,
    modalidade: app_commands.Choice[str],
    cargo: discord.Role,
    vencedores: app_commands.Range[int, 1, 20],
    emoji: str | None = None,
    canal: discord.TextChannel | None = None,
    titulo: str | None = None,
    descricao: str | None = None,
    imagem: str | None = None,
    config_salva: str | None = None,
):
    await interaction.response.defer(ephemeral=True)

    if interaction.guild is None:
        await interaction.edit_original_response(content="Este comando só pode ser usado em um servidor.")
        return

    # ── Modalidade: carregar config salva ──────────────────────────────────────
    if modalidade.value == "salvo":
        guild_configs = DYNAMIC_CONFIGS.get(str(interaction.guild.id), {})
        if not guild_configs:
            await interaction.edit_original_response(
                content="Não há configurações salvas neste servidor. Use a modalidade **Reação premiada** para criar e salvar um evento."
            )
            return
        if config_salva and config_salva in guild_configs:
            draft = dict(guild_configs[config_salva])
            # sobrescreve cargo e vencedores com os valores fornecidos agora
            draft["role_id"] = cargo.id
            draft["winner_limit"] = vencedores
            if not draft.get("winning_emoji"):
                draft["winning_emoji"] = "🎁"
        elif config_salva:
            await interaction.edit_original_response(
                content=f"Configuração **{config_salva}** não encontrada. Confira o nome ou deixe o campo vazio para ver as disponíveis."
            )
            return
        else:
            # Mostrar lista de configs disponíveis
            names = "\n".join(f"• `{n}`" for n in list(guild_configs)[:20])
            await interaction.edit_original_response(
                content=f"Informe o nome de uma das configurações salvas abaixo no parâmetro `config_salva`:\n{names}"
            )
            return
    else:
        # ── Modalidade: reação premiada (nova configuração) ────────────────────
        emoji_raw = (emoji or "🎁").strip()
        parsed_emoji = parse_dynamic_emoji(emoji_raw)
        if parsed_emoji is None:
            await interaction.edit_original_response(
                content="Emoji inválido. Use um emoji Unicode (ex: 🎁) ou um emoji personalizado do servidor (ex: `<:nome:ID>`)."
            )
            return
        winning_emoji_key = reaction_key(parsed_emoji)

        role_display = cargo.mention
        winner_plural = "vencedor" if vencedores == 1 else "vencedores"

        draft_title = (titulo or "🎉 Admin-Abuzze").strip()
        draft_description = (
            descricao.strip()
            if descricao
            else (
                f"🔥 **O ADMIN ABUZZE COMEÇOU!** 🔥\n\n"
                f"⚡ **ATENÇÃO, MEMBROS!** A disputa já começou!\n\n"
                f"🎯 Os **{vencedores} primeiros membros** que reagirem com o **emoji secreto** "
                f"**após algum membro da STAFF reagir** irão ganhar o **cargo de prêmio**! 🏆\n\n"
                f"🍀 **Boa sorte a todos!** Quem será rápido o suficiente para adivinhar e garantir o prêmio? 👀\n\n"
                f"🎁 **Prêmio:** {role_display}"
            )
        )

        draft = {
            "title": draft_title,
            "description": draft_description,
            "emoji": emoji_raw,
            "winning_emoji": winning_emoji_key,
            "winner_limit": vencedores,
            "color": "5865F2",
            "image_url": (imagem or "").strip(),
            "role_id": cargo.id,
            "announcement_title": "🏆 Resultado do Admin-Abuzze",
            "announcement_description": (
                f"🎉 **Temos nossos {winner_plural}!**\n\n"
                f"Parabéns aos **{vencedores} membros mais rápidos** que reagiram e garantiram o prêmio! 🔥\n\n"
                f"🥇 **{winner_plural.capitalize()}:** {{winners}}\n\n"
                f"🎁 **Prêmio:** {{role}}\n\n"
                f"👏 Obrigado a todos que participaram!"
            ),
            "announcement_color": "5865F2",
            "announcement_image_url": "",
        }

        # Salva no cache de rascunho para eventuais ajustes finos via botões
        DYNAMIC_DRAFTS[dynamic_draft_key(interaction)] = draft

    # ── Montar preview da embed e publicar ────────────────────────────────────
    target_channel = canal or interaction.channel
    if not isinstance(target_channel, discord.TextChannel):
        await interaction.edit_original_response(
            content="Canal inválido. Especifique um canal de texto ou use o comando dentro de um canal de texto."
        )
        return

    preview_embed = discord.Embed(
        title=draft["title"],
        description=(
            f"{draft['description']}\n\n"
            f"🏆 Ganharão os **{vencedores} primeiros membros que reagirem**."
        ),
        color=int(draft["color"], 16) if isinstance(draft.get("color"), str) else 0x5865F2
    )
    preview_embed.add_field(name="👑 Cargo premiado", value=cargo.mention, inline=True)
    preview_embed.add_field(name="🏅 Vencedores", value=str(vencedores), inline=True)
    preview_embed.add_field(name="🔒 Emoji secreto (Staff)", value=f"||{draft.get('emoji', '🎁')}|| (oculto)", inline=True)
    if draft.get("image_url"):
        preview_embed.set_image(url=draft["image_url"])
    preview_embed.set_footer(text="O emoji secreto NÃO será revelado na mensagem pública do canal.")

    key = dynamic_draft_key(interaction)
    await interaction.edit_original_response(
        content=f"**Prévia do evento** — será publicado em {target_channel.mention}. Confirme abaixo:",
        embed=preview_embed,
        view=_AdminAbuzzeConfirmView(key, target_channel.id),
    )


class _AdminAbuzzeConfirmView(discord.ui.View):
    """View de confirmação rápida antes de publicar o Admin-Abuzze."""

    def __init__(self, draft_key: str, channel_id: int):
        super().__init__(timeout=300)
        self.draft_key = draft_key
        self.channel_id = channel_id

    @discord.ui.button(label="Publicar evento", style=discord.ButtonStyle.success, emoji="📨")
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = bot.get_channel(self.channel_id)
        draft = DYNAMIC_DRAFTS.get(self.draft_key)
        if not isinstance(channel, discord.TextChannel) or draft is None:
            await interaction.response.send_message("Canal ou configuração indisponível.", ephemeral=True)
            return
        await publish_dynamic(interaction, draft, channel)

    @discord.ui.button(label="Ajustar configurações", style=discord.ButtonStyle.secondary, emoji="⚙️")
    async def adjust(self, interaction: discord.Interaction, button: discord.ui.Button):
        draft = DYNAMIC_DRAFTS.get(self.draft_key)
        if draft is None:
            await interaction.response.send_message("Rascunho não encontrado.", ephemeral=True)
            return
        await interaction.response.send_message(
            content="Use os botões abaixo para ajustar os detalhes do evento:",
            embed=dynamic_config_embed(draft),
            view=DynamicConfigView(),
            ephemeral=True,
        )

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.danger, emoji="❌")
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        DYNAMIC_DRAFTS.pop(self.draft_key, None)
        await interaction.response.edit_message(content="Evento cancelado.", embed=None, view=None)



def setup_modules():
    from importlib import import_module

    from apoiador import setup as setup_apoiador
    from admin_abuzze import setup as setup_admin
    from mensagem import setup as setup_mensagem
    from wl import setup as setup_wl
    from worl import setup as setup_worl
    from sugestoes import setup as setup_sugestoes
    from roleta import setup as setup_roleta
    from anuncio import setup as setup_anuncio
    from torneio import setup as setup_torneio
    from intermédio_coins import setup as setup_middleman
    from punição import setup as setup_punishment
    from parceria import setup as setup_partnerships
    from formulario import setup as setup_formulario
    from recrutamento import setup as setup_recrutamento
    setup_votacao_staff = import_module("votacao-staff").setup

    setup_welcome = import_module("boas-vindas").setup

    setup_ticket(bot)
    setup_partnerships(bot)
    setup_formulario(bot, only_bot_owner)
    setup_recrutamento(bot, only_bot_owner)
    setup_votacao_staff(bot)
    setup_apoiador(bot, only_bot_owner)
    setup_admin(bot, only_bot_owner, PanelManagerView)
    setup_mensagem(bot, only_bot_owner)
    setup_wl(bot, only_bot_owner)
    setup_worl(bot, only_bot_owner)
    setup_sugestoes(bot, only_bot_owner)
    setup_roleta(bot, only_bot_owner)
    setup_anuncio(bot, only_bot_owner)
    setup_torneio(bot, only_bot_owner)
    setup_middleman(bot)
    setup_punishment(bot, only_bot_owner)
    setup_welcome(bot, only_bot_owner)


setup_modules()


if __name__ == "__main__":
    bot.run(os.environ["DISCORD_TOKEN"])
