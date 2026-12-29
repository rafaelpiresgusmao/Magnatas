"""Votação comunitária para escolher o Staff do Mês por área."""

import json
import logging
import os
import uuid
from collections import Counter

import discord
from discord import app_commands


DATA_FILE = "votacao_staff.json"
LOGGER = logging.getLogger(__name__)


def load_data() -> dict:
    if not os.path.exists(DATA_FILE):
        return {"guilds": {}, "polls": {}}
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)
    except (json.JSONDecodeError, OSError):
        LOGGER.exception("Não foi possível carregar as votações de staff.")
        return {"guilds": {}, "polls": {}}
    if not isinstance(data, dict):
        LOGGER.error("O arquivo de votação de staff não contém um objeto JSON.")
        return {"guilds": {}, "polls": {}}
    data.setdefault("guilds", {})
    data.setdefault("polls", {})
    return data


def save_data() -> None:
    with open(DATA_FILE, "w", encoding="utf-8") as file:
        json.dump(DATA, file, ensure_ascii=False, indent=2)


DATA = load_data()


def get_guild_config(guild_id: int) -> dict:
    return DATA["guilds"].setdefault(
        str(guild_id),
        {
            "channel_id": None,
            "areas": {},
        },
    )


def build_dashboard_embed(guild: discord.Guild, config: dict) -> discord.Embed:
    channel = guild.get_channel(int(config["channel_id"])) if config.get("channel_id") else None
    areas = []
    for role_id, area in list(config.get("areas", {}).items())[:20]:
        role = guild.get_role(int(role_id))
        areas.append(role.mention if role else discord.utils.escape_markdown(area.get("name", "Cargo removido")))
    if len(config.get("areas", {})) > 20:
        areas.append(f"… e mais {len(config['areas']) - 20} área(s).")

    active_polls = sum(
        1
        for poll in DATA["polls"].values()
        if poll.get("guild_id") == guild.id and poll.get("status") == "open"
    )
    embed = discord.Embed(
        title="🏆 Votação do Staff do Mês",
        description=(
            "Configure o canal e as áreas candidatas, depois inicie uma votação.\n\n"
            f"**Canal das votações:** {channel.mention if channel else 'Não configurado'}\n"
            f"**Áreas configuradas:** {', '.join(areas) if areas else 'Nenhuma'}\n"
            f"**Votações abertas:** {active_polls}\n\n"
            "Todos os membros do servidor podem votar. Em cada votação, apenas integrantes "
            "do cargo da área selecionada podem ser escolhidos. Cada membro pode votar uma vez."
        ),
        color=0xF1C40F,
    )
    return embed


async def show_dashboard(
    interaction: discord.Interaction,
    notice: str | None = None,
) -> None:
    guild = interaction.guild
    if guild is None:
        await interaction.response.send_message(
            "Este painel só pode ser usado dentro de um servidor.",
            ephemeral=True,
        )
        return
    config = get_guild_config(guild.id)
    await interaction.response.send_message(
        content=notice,
        embed=build_dashboard_embed(guild, config),
        view=StaffDashboardView(),
        ephemeral=True,
    )


async def report_view_error(
    interaction: discord.Interaction,
    error: Exception,
    context: str,
) -> None:
    LOGGER.error(
        "Falha %s na votação do Staff do Mês (servidor %s, interação %s).",
        context,
        interaction.guild_id,
        interaction.id,
        exc_info=(type(error), error, error.__traceback__),
    )
    try:
        message = "Não foi possível concluir esta ação. Avise um administrador."
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)
    except discord.HTTPException:
        LOGGER.exception(
            "Não foi possível responder à interação da votação %s.",
            interaction.id,
        )


async def is_staff(interaction: discord.Interaction) -> bool:
    guild = interaction.guild
    member = interaction.user
    if guild is None or not isinstance(member, discord.Member):
        return False
    if (
        member.guild_permissions.administrator
        or member.guild_permissions.manage_guild
        or member.guild_permissions.manage_channels
    ):
        return True
    if await interaction.client.is_owner(member):
        return True
    area_role_ids = {
        int(role_id)
        for role_id in get_guild_config(guild.id).get("areas", {})
    }
    return any(role.id in area_role_ids for role in member.roles)


async def is_bot_owner(interaction: discord.Interaction) -> bool:
    return await interaction.client.is_owner(interaction.user)


async def can_close_poll(interaction: discord.Interaction, poll: dict) -> bool:
    member = interaction.user
    if not isinstance(member, discord.Member):
        return False
    if (
        member.guild_permissions.administrator
        or member.guild_permissions.manage_guild
        or member.guild_permissions.manage_channels
    ):
        return True
    if await interaction.client.is_owner(member):
        return True
    return any(role.id == int(poll["role_id"]) for role in member.roles)


class StaffView(discord.ui.View):
    async def on_error(
        self,
        interaction: discord.Interaction,
        error: Exception,
        item: discord.ui.Item,
    ):
        await report_view_error(interaction, error, f"no componente {item.custom_id}")


class StaffChannelModal(discord.ui.Modal, title="Canal das votações"):
    channel_id = discord.ui.TextInput(
        label="ID do canal público de votação",
        placeholder="Deixe vazio para remover o canal configurado",
        required=False,
        max_length=25,
    )

    def __init__(self, guild_id: int):
        super().__init__()
        self.guild_id = guild_id
        configured_id = get_guild_config(guild_id).get("channel_id")
        self.channel_id.default = str(configured_id or "")

    async def on_submit(self, interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message(
                "Este formulário só pode ser usado dentro de um servidor.",
                ephemeral=True,
            )
            return

        value = str(self.channel_id.value).strip()
        channel = None
        if value:
            if not value.isdecimal():
                await interaction.response.send_message(
                    "O ID do canal deve conter apenas números.",
                    ephemeral=True,
                )
                return
            channel = guild.get_channel(int(value))
            if not isinstance(channel, discord.TextChannel):
                await interaction.response.send_message(
                    "Não encontrei um canal de texto válido com esse ID neste servidor.",
                    ephemeral=True,
                )
                return

        get_guild_config(self.guild_id)["channel_id"] = channel.id if channel else None
        save_data()
        await show_dashboard(interaction, "Canal das votações salvo.")

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        await report_view_error(interaction, error, "ao salvar o canal")


class AreaRoleSelect(discord.ui.RoleSelect):
    def __init__(self, action: str, owner_id: int):
        labels = {
            "add": "Escolha o cargo que representa a área",
            "remove": "Escolha a área que deseja remover",
            "start": "Escolha a área desta votação",
        }
        super().__init__(
            placeholder=labels[action],
            min_values=1,
            max_values=1,
            custom_id=f"staff-vote:area:{action}:{owner_id}",
        )
        self.action = action
        self.owner_id = owner_id

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Somente a pessoa que abriu este painel pode usá-lo.",
                ephemeral=True,
            )
            return
        if interaction.guild is None or not self.values:
            await interaction.response.send_message(
                "Não foi possível identificar o servidor ou o cargo selecionado.",
                ephemeral=True,
            )
            return

        role = self.values[0]
        config = get_guild_config(interaction.guild.id)
        areas = config.setdefault("areas", {})
        role_key = str(role.id)

        if self.action == "add":
            if role.is_default():
                await interaction.response.send_message(
                    "O cargo @everyone não pode ser usado como uma área da staff.",
                    ephemeral=True,
                )
                return
            areas[role_key] = {"name": role.name}
            save_data()
            await show_dashboard(interaction, f"A área {role.mention} foi adicionada.")
            return

        if self.action == "remove":
            if role_key not in areas:
                await interaction.response.send_message(
                    "Esse cargo não está cadastrado como uma área.",
                    ephemeral=True,
                )
                return
            del areas[role_key]
            save_data()
            await show_dashboard(interaction, f"A área {role.name} foi removida.")
            return

        if role_key not in areas:
            await interaction.response.send_message(
                "Esse cargo não está cadastrado. Adicione a área antes de iniciar uma votação.",
                ephemeral=True,
            )
            return
        await create_poll(interaction, role)


class AreaRoleSelectView(StaffView):
    def __init__(self, action: str, owner_id: int):
        super().__init__(timeout=300)
        self.add_item(AreaRoleSelect(action, owner_id))


class StaffDashboardView(StaffView):
    def __init__(self):
        super().__init__(timeout=300)

    @discord.ui.button(label="Definir canal", style=discord.ButtonStyle.secondary, emoji="📍")
    async def set_channel(self, interaction: discord.Interaction, _button: discord.ui.Button):
        if interaction.guild is None:
            await interaction.response.send_message("Use este painel em um servidor.", ephemeral=True)
            return
        await interaction.response.send_modal(StaffChannelModal(interaction.guild.id))

    @discord.ui.button(label="Adicionar área", style=discord.ButtonStyle.success, emoji="➕")
    async def add_area(self, interaction: discord.Interaction, _button: discord.ui.Button):
        if interaction.guild is None:
            await interaction.response.send_message("Use este painel em um servidor.", ephemeral=True)
            return
        await interaction.response.send_message(
            "Selecione o cargo que poderá concorrer nesta área:",
            embed=build_dashboard_embed(interaction.guild, get_guild_config(interaction.guild.id)),
            view=AreaRoleSelectView("add", interaction.user.id),
            ephemeral=True,
        )

    @discord.ui.button(label="Remover área", style=discord.ButtonStyle.danger, emoji="🗑️")
    async def remove_area(self, interaction: discord.Interaction, _button: discord.ui.Button):
        if interaction.guild is None or not get_guild_config(interaction.guild.id).get("areas"):
            await interaction.response.send_message(
                "Não há áreas configuradas para remover.",
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            "Selecione o cargo da área que deseja remover:",
            embed=build_dashboard_embed(interaction.guild, get_guild_config(interaction.guild.id)),
            view=AreaRoleSelectView("remove", interaction.user.id),
            ephemeral=True,
        )

    @discord.ui.button(label="Iniciar votação", style=discord.ButtonStyle.primary, emoji="🗳️")
    async def start_poll(self, interaction: discord.Interaction, _button: discord.ui.Button):
        if interaction.guild is None or not get_guild_config(interaction.guild.id).get("areas"):
            await interaction.response.send_message(
                "Configure pelo menos uma área antes de iniciar a votação.",
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            "Escolha a área que concorrerá ao Staff do Mês:",
            embed=build_dashboard_embed(interaction.guild, get_guild_config(interaction.guild.id)),
            view=AreaRoleSelectView("start", interaction.user.id),
            ephemeral=True,
        )


def poll_embed(role: discord.Role) -> discord.Embed:
    embed = discord.Embed(
        title=f"🏆 Staff do Mês — {role.name}",
        description=(
            f"**Área:** {role.mention}\n\n"
            "Escolha uma pessoa que faça parte dessa equipe. "
            "Todos os membros do servidor podem votar, e cada pessoa tem um voto.\n\n"
            "A votação será encerrada por um membro da equipe ou administrador."
        ),
        color=0xF1C40F,
    )
    embed.set_footer(text="Vote pelo seletor abaixo.")
    return embed


async def create_poll(interaction: discord.Interaction, role: discord.Role) -> None:
    guild = interaction.guild
    if guild is None:
        await interaction.response.send_message(
            "Este comando só pode ser usado dentro de um servidor.",
            ephemeral=True,
        )
        return
    config = get_guild_config(guild.id)
    channel_id = config.get("channel_id")
    channel = guild.get_channel(int(channel_id)) if channel_id else None
    if not isinstance(channel, discord.TextChannel):
        await interaction.response.send_message(
            "Configure um canal de texto válido antes de iniciar a votação.",
            ephemeral=True,
        )
        return
    if any(
        poll.get("guild_id") == guild.id
        and poll.get("role_id") == role.id
        and poll.get("status") == "open"
        for poll in DATA["polls"].values()
    ):
        await interaction.response.send_message(
            f"Já existe uma votação aberta para a área {role.mention}.",
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True)
    poll_id = uuid.uuid4().hex
    poll = {
        "guild_id": guild.id,
        "channel_id": channel.id,
        "message_id": None,
        "role_id": role.id,
        "role_name": role.name,
        "status": "open",
        "created_at": str(discord.utils.utcnow()),
        "votes": {},
    }
    try:
        message = await channel.send(
            embed=poll_embed(role),
            view=StaffPollView(poll_id),
        )
    except discord.Forbidden:
        await interaction.followup.send(
            "Não tenho permissão para publicar a votação nesse canal.",
            ephemeral=True,
        )
        return
    except discord.HTTPException:
        LOGGER.exception("Falha ao publicar votação no servidor %s.", guild.id)
        await interaction.followup.send(
            "O Discord não conseguiu publicar a votação. Tente novamente.",
            ephemeral=True,
        )
        return

    poll["message_id"] = message.id
    DATA["polls"][poll_id] = poll
    save_data()
    await interaction.followup.send(
        f"Votação da área {role.mention} publicada em {channel.mention}.",
        ephemeral=True,
    )


class StaffCandidateSelect(discord.ui.UserSelect):
    def __init__(self, poll_id: str):
        super().__init__(
            placeholder="Escolha o candidato da sua área",
            min_values=1,
            max_values=1,
            custom_id=f"staff-vote:candidate:{poll_id}",
        )
        self.poll_id = poll_id

    async def callback(self, interaction: discord.Interaction):
        poll = DATA["polls"].get(self.poll_id)
        if poll is None or poll.get("status") != "open":
            await interaction.response.send_message(
                "Esta votação não está mais aberta.",
                ephemeral=True,
            )
            return
        if interaction.guild is None or interaction.guild.id != poll["guild_id"]:
            await interaction.response.send_message(
                "Esta votação só pode ser usada no servidor em que foi criada.",
                ephemeral=True,
            )
            return
        if interaction.user.bot:
            await interaction.response.send_message(
                "Contas de bot não podem votar.",
                ephemeral=True,
            )
            return

        voter_key = str(interaction.user.id)
        votes = poll.setdefault("votes", {})
        if voter_key in votes:
            await interaction.response.send_message(
                "Você já registrou seu voto nesta votação.",
                ephemeral=True,
            )
            return
        if not self.values or not isinstance(self.values[0], discord.Member):
            await interaction.response.send_message(
                "Selecione um membro válido do servidor.",
                ephemeral=True,
            )
            return

        candidate = self.values[0]
        role_id = int(poll["role_id"])
        if candidate.bot or not any(role.id == role_id for role in candidate.roles):
            await interaction.response.send_message(
                "O candidato escolhido não pertence à área desta votação.",
                ephemeral=True,
            )
            return

        votes[voter_key] = candidate.id
        save_data()
        await interaction.response.send_message(
            f"Seu voto para {candidate.mention} foi registrado.",
            ephemeral=True,
        )


class EndStaffPollButton(discord.ui.Button):
    def __init__(self, poll_id: str):
        super().__init__(
            label="Encerrar votação",
            style=discord.ButtonStyle.danger,
            emoji="🔒",
            custom_id=f"staff-vote:end:{poll_id}",
        )
        self.poll_id = poll_id

    async def callback(self, interaction: discord.Interaction):
        poll = DATA["polls"].get(self.poll_id)
        if poll is None or poll.get("status") != "open":
            await interaction.response.send_message(
                "Esta votação já foi encerrada.",
                ephemeral=True,
            )
            return
        if not await can_close_poll(interaction, poll):
            await interaction.response.send_message(
                "Somente a equipe desta área ou um administrador pode encerrar a votação.",
                ephemeral=True,
            )
            return
        if interaction.message is None:
            await interaction.response.send_message(
                "Não encontrei a mensagem da votação.",
                ephemeral=True,
            )
            return

        votes = poll.get("votes", {})
        counts = Counter(int(candidate_id) for candidate_id in votes.values())
        total_votes = len(votes)
        result = discord.Embed(
            title=f"🏆 Resultado — Staff do Mês: {poll['role_name']}",
            color=0xF1C40F,
        )
        if not counts:
            result.description = "A votação foi encerrada sem votos."
        else:
            highest_count = max(counts.values())
            winners = [candidate_id for candidate_id, count in counts.items() if count == highest_count]
            if len(winners) == 1:
                result.description = (
                    f"Vencedor: <@{winners[0]}>\n"
                    f"Votos recebidos: **{highest_count}** de **{total_votes}**."
                )
                poll["winner_id"] = winners[0]
            else:
                result.description = (
                    f"Empate entre {', '.join(f'<@{winner_id}>' for winner_id in winners)}.\n"
                    f"Cada um recebeu **{highest_count}** voto(s)."
                )
                poll["winner_id"] = None
        result.set_footer(text="Votação encerrada.")

        await interaction.response.defer(ephemeral=True)
        try:
            await interaction.message.edit(embed=result, view=None)
        except discord.Forbidden:
            await interaction.followup.send(
                "Não tenho permissão para atualizar a mensagem da votação.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            LOGGER.exception("Falha ao encerrar votação %s.", self.poll_id)
            await interaction.followup.send(
                "O Discord não conseguiu atualizar o resultado. Tente novamente.",
                ephemeral=True,
            )
            return

        poll["status"] = "closed"
        poll["closed_at"] = str(discord.utils.utcnow())
        save_data()
        await interaction.followup.send("Votação encerrada.", ephemeral=True)


class StaffPollView(StaffView):
    def __init__(self, poll_id: str):
        super().__init__(timeout=None)
        self.add_item(StaffCandidateSelect(poll_id))
        self.add_item(EndStaffPollButton(poll_id))


def build_vote_audit_pages(
    guild_id: int,
    role_id: int,
    area_name: str,
) -> list[discord.Embed]:
    polls = [
        poll
        for poll in DATA["polls"].values()
        if poll.get("guild_id") == guild_id and poll.get("role_id") == role_id
    ]
    polls.sort(
        key=lambda poll: str(poll.get("created_at") or poll.get("closed_at") or ""),
        reverse=True,
    )
    if not polls:
        return [
            discord.Embed(
                title=f"📊 Votos — {area_name}",
                description="Ainda não há votações registradas para esta área.",
                color=0x5865F2,
            )
        ]

    records: list[tuple[str, str]] = []
    total_votes = 0
    for poll_number, poll in enumerate(polls, start=1):
        status = "Aberta" if poll.get("status") == "open" else "Encerrada"
        poll_date = poll.get("created_at") or poll.get("closed_at")
        date_text = f" · {poll_date[:10]}" if poll_date else ""
        votes = poll.get("votes", {})
        if not votes:
            records.append(
                (
                    f"Votação {poll_number} — {status}{date_text}",
                    "Nenhum voto registrado.",
                )
            )
            continue
        for voter_id, candidate_id in votes.items():
            total_votes += 1
            records.append(
                (
                    f"Votação {poll_number} — {status}{date_text}",
                    f"**Membro:** <@{voter_id}>\n**Votou em:** <@{candidate_id}>",
                )
            )

    page_fields = [records[index:index + 20] for index in range(0, len(records), 20)]
    page_count = len(page_fields)
    pages = []
    for page_number, fields in enumerate(page_fields, start=1):
        embed = discord.Embed(
            title=f"📊 Votos — {area_name}",
            description=(
                f"Votações registradas: **{len(polls)}** · "
                f"Votos: **{total_votes}**\n"
                "Consulta privada e somente leitura."
            ),
            color=0x5865F2,
        )
        for name, value in fields:
            embed.add_field(name=name, value=value, inline=False)
        embed.set_footer(text=f"Página {page_number}/{page_count}")
        pages.append(embed)
    return pages


class VoteAuditView(discord.ui.View):
    def __init__(self, owner_id: int, pages: list[discord.Embed]):
        super().__init__(timeout=300)
        self.owner_id = owner_id
        self.pages = pages
        self.page_index = 0
        self.previous_page.disabled = True
        self.next_page.disabled = len(pages) <= 1

    async def show_page(self, interaction: discord.Interaction, page_index: int):
        if interaction.user.id != self.owner_id or not await interaction.client.is_owner(interaction.user):
            await interaction.response.send_message(
                "Somente o dono do bot pode consultar esta votação.",
                ephemeral=True,
            )
            return
        self.page_index = page_index
        self.previous_page.disabled = self.page_index == 0
        self.next_page.disabled = self.page_index == len(self.pages) - 1
        await interaction.response.edit_message(
            embed=self.pages[self.page_index],
            view=self,
        )

    @discord.ui.button(label="Anterior", style=discord.ButtonStyle.secondary, emoji="⬅️")
    async def previous_page(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.show_page(interaction, max(0, self.page_index - 1))

    @discord.ui.button(label="Próxima", style=discord.ButtonStyle.secondary, emoji="➡️")
    async def next_page(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.show_page(interaction, min(len(self.pages) - 1, self.page_index + 1))

    async def on_error(
        self,
        interaction: discord.Interaction,
        error: Exception,
        item: discord.ui.Item,
    ):
        await report_view_error(interaction, error, "ao consultar o histórico de votos")


class VoteAuditAreaSelect(discord.ui.RoleSelect):
    def __init__(self, owner_id: int):
        super().__init__(
            placeholder="Selecione o cargo da área",
            min_values=1,
            max_values=1,
            custom_id=f"staff-vote:audit:{owner_id}",
        )
        self.owner_id = owner_id

    async def callback(self, interaction: discord.Interaction):
        if (
            interaction.user.id != self.owner_id
            or not await interaction.client.is_owner(interaction.user)
        ):
            await interaction.response.send_message(
                "Somente o dono do bot pode consultar esta votação.",
                ephemeral=True,
            )
            return
        if interaction.guild is None or not self.values:
            await interaction.response.send_message(
                "Não foi possível identificar o servidor ou a área selecionada.",
                ephemeral=True,
            )
            return

        role = self.values[0]
        areas = get_guild_config(interaction.guild.id).get("areas", {})
        area = areas.get(str(role.id))
        if area is None:
            await interaction.response.send_message(
                "O cargo escolhido não está cadastrado como uma área da staff.",
                ephemeral=True,
            )
            return

        area_name = area.get("name") or role.name
        pages = build_vote_audit_pages(interaction.guild.id, role.id, area_name)
        view = VoteAuditView(self.owner_id, pages)
        await interaction.response.edit_message(
            content=None,
            embed=pages[0],
            view=view if len(pages) > 1 else None,
        )


class VoteAuditAreaView(discord.ui.View):
    def __init__(self, owner_id: int):
        super().__init__(timeout=300)
        self.add_item(VoteAuditAreaSelect(owner_id))

    async def on_error(
        self,
        interaction: discord.Interaction,
        error: Exception,
        item: discord.ui.Item,
    ):
        await report_view_error(interaction, error, "ao selecionar a área para auditoria")


def setup(bot):
    for poll_id, poll in DATA["polls"].items():
        if poll.get("status") == "open":
            bot.add_view(StaffPollView(poll_id))

    @bot.tree.command(
        name="votacao-staff",
        description="Configura e administra a votação do Staff do Mês",
    )
    @app_commands.check(is_staff)
    async def votacao_staff(interaction: discord.Interaction):
        await show_dashboard(interaction)

    @bot.tree.command(
        name="ver-votos",
        description="Consulta os votos registrados em uma área da staff",
    )
    @app_commands.check(is_bot_owner)
    async def ver_votos(interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message(
                "Use este comando dentro do servidor cujos votos deseja consultar.",
                ephemeral=True,
            )
            return

        areas = get_guild_config(guild.id).get("areas", {})
        if not areas:
            await interaction.response.send_message(
                "Não há áreas configuradas para consultar.",
                ephemeral=True,
            )
            return

        embed = discord.Embed(
            title="🔒 Consulta privada de votos",
            description=(
                "Selecione uma área para consultar os votos de cada membro e o candidato escolhido. "
                "Esta consulta é somente leitura."
            ),
            color=0x5865F2,
        )
        await interaction.response.send_message(
            embed=embed,
            view=VoteAuditAreaView(interaction.user.id),
            ephemeral=True,
        )

    return votacao_staff
