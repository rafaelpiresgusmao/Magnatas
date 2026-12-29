"""Inscrições e chaves para torneios do servidor."""

import asyncio
import json
import os
import random
from urllib.parse import urlparse

import discord
from discord import app_commands


DATA_FILE = "torneios.json"
SIGNUP_CUSTOM_ID = "torneio:inscrever"


def load_data() -> dict:
    if not os.path.exists(DATA_FILE):
        return {"events": {}}
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)
    except (json.JSONDecodeError, OSError):
        return {"events": {}}
    data.setdefault("events", {})
    return data


DATA = load_data()
_EVENT_LOCKS: dict[str, asyncio.Lock] = {}


async def defer_ephemeral(interaction: discord.Interaction) -> bool | None:
    if interaction.response.is_done():
        print(f"Interação de torneio já respondida; ignorando: {interaction.id}")
        return False
    try:
        await interaction.response.defer(ephemeral=True, thinking=True)
    except discord.InteractionResponded:
        return False
    except discord.NotFound as error:
        if error.code != 10062:
            raise
        print(f"Interação de torneio expirada antes da resposta: {interaction.id}")
        return None
    except discord.HTTPException as error:
        if error.code != 40060:
            raise
        print(f"Interação de torneio já respondida; ignorando: {interaction.id}")
        return False
    return True


async def send_ephemeral(
    interaction: discord.Interaction,
    content: str,
    *,
    deferred: bool = False,
    allowed_mentions: discord.AllowedMentions | None = None,
) -> None:
    try:
        if deferred:
            await interaction.edit_original_response(
                content=content, allowed_mentions=allowed_mentions
            )
        elif interaction.response.is_done():
            await interaction.followup.send(
                content, ephemeral=True, allowed_mentions=allowed_mentions
            )
        else:
            await interaction.response.send_message(
                content, ephemeral=True, allowed_mentions=allowed_mentions
            )
    except discord.InteractionResponded:
        await interaction.followup.send(
            content, ephemeral=True, allowed_mentions=allowed_mentions
        )
    except discord.HTTPException as error:
        if error.code != 40060:
            if isinstance(error, discord.NotFound) and error.code == 10062:
                print(f"Interação de torneio expirada ao responder: {interaction.id}")
                return
            raise
        try:
            await interaction.followup.send(
                content, ephemeral=True, allowed_mentions=allowed_mentions
            )
        except discord.NotFound as followup_error:
            if followup_error.code != 10062:
                raise
            print(f"Interação de torneio expirada ao responder: {interaction.id}")


def save_data() -> None:
    with open(DATA_FILE, "w", encoding="utf-8") as file:
        json.dump(DATA, file, ensure_ascii=False, indent=2)


def get_event(panel_id: int | str) -> dict | None:
    return DATA["events"].get(str(panel_id))


def member_missing_required_roles(
    member: discord.Member, required_role_ids: list[int]
) -> list[int]:
    member_role_ids = {role.id for role in member.roles}
    return [
        role_id for role_id in required_role_ids if role_id not in member_role_ids
    ]


def active_tournament_pages(guild_id: int) -> list[str]:
    events = sorted(
        (
            (panel_id, event)
            for panel_id, event in DATA["events"].items()
            if int(event.get("guild_id", 0)) == guild_id
            and event.get("status") == "open"
        ),
        key=lambda item: int(item[0]),
        reverse=True,
    )
    if not events:
        return []

    pages = []
    lines = []
    page_length = 0
    for panel_id, event in events:
        title = discord.utils.escape_mentions(
            discord.utils.escape_markdown(str(event.get("title") or "Torneio sem título"))
        )
        channel_id = int(event["channel_id"])
        participant_count = len(event.get("participants", []))
        participant_limit = int(event["participant_limit"])
        line = (
            f"• **{title}** — ID do painel: `{panel_id}` — "
            f"Inscritos: **{participant_count}/{participant_limit}** — "
            f"Canal: `{channel_id}`"
        )
        if lines and page_length + len(line) + 1 > 1900:
            pages.append("\n".join(lines))
            lines = []
            page_length = 0
        lines.append(line)
        page_length += len(line) + 1

    if lines:
        pages.append("\n".join(lines))
    return pages


async def send_ephemeral_pages(
    interaction: discord.Interaction,
    pages: list[str],
    *,
    deferred: bool,
) -> None:
    if not pages:
        return
    await send_ephemeral(interaction, pages[0], deferred=deferred)
    for page in pages[1:]:
        try:
            await interaction.followup.send(
                page,
                ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.NotFound as error:
            if error.code != 10062:
                raise
            print(f"Interação de torneio expirada ao listar torneios: {interaction.id}")
            return


def event_embed(event: dict) -> discord.Embed:
    participants = event["participants"]
    limit = int(event["participant_limit"])
    embed = discord.Embed(
        title=event["title"],
        description=event["description"],
        color=int(event["color"]),
    )
    embed.add_field(
        name="Inscritos",
        value=f"**{len(participants)}/{limit}**",
        inline=True,
    )
    embed.add_field(
        name="Cargo de participante",
        value=f"<@&{event['role_id']}>",
        inline=True,
    )
    required_role_ids = event.get("required_role_ids", [])
    if required_role_ids:
        embed.add_field(
            name="Cargos obrigatórios para inscrição",
            value="\n".join(f"<@&{role_id}>" for role_id in required_role_ids),
            inline=False,
        )
    if event.get("image_url"):
        embed.set_image(url=event["image_url"])
    if event["status"] != "open":
        status_text = "Inscrições encerradas"
    elif len(participants) >= limit:
        status_text = "Vagas preenchidas"
    else:
        status_text = "Inscrições abertas • clique no botão para participar"
    embed.set_footer(text=status_text)
    return embed


def signup_view(disabled: bool = False) -> discord.ui.View:
    return TournamentSignupView(disabled=disabled)


async def refresh_panel(
    channel: discord.TextChannel,
    event: dict,
    *,
    attachments: list[discord.File] | None = None,
) -> discord.Message:
    message = await channel.fetch_message(int(event["message_id"]))
    closed = event["status"] != "open" or (
        len(event["participants"]) >= int(event["participant_limit"])
    )
    if attachments is None:
        await message.edit(
            embed=event_embed(event),
            view=signup_view(disabled=closed),
        )
    else:
        await message.edit(
            embed=event_embed(event),
            view=signup_view(disabled=closed),
            attachments=attachments,
        )
    return message


class TournamentSignupView(discord.ui.View):
    def __init__(self, disabled: bool = False):
        super().__init__(timeout=None)
        self.children[0].disabled = disabled

    @discord.ui.button(
        label="Inscrever-se",
        emoji="🏆",
        style=discord.ButtonStyle.success,
        custom_id=SIGNUP_CUSTOM_ID,
    )
    async def join(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        deferred = await defer_ephemeral(interaction)
        if deferred is not True:
            return

        message = interaction.message
        guild = interaction.guild
        member = interaction.user
        if message is None or guild is None or not isinstance(member, discord.Member):
            await send_ephemeral(
                interaction,
                "A inscrição só pode ser feita dentro do servidor.",
                deferred=True,
            )
            return

        event_key = str(message.id)
        event = get_event(event_key)
        if event is None or int(event["guild_id"]) != guild.id:
            await send_ephemeral(
                interaction, "Este torneio não foi encontrado.", deferred=True
            )
            return

        lock = _EVENT_LOCKS.setdefault(event_key, asyncio.Lock())
        async with lock:
            if event["status"] != "open":
                await send_ephemeral(
                    interaction,
                    "As inscrições deste torneio já foram encerradas.",
                    deferred=True,
                )
                return
            if member.id in event["participants"]:
                await send_ephemeral(
                    interaction,
                    "Você já está inscrito neste torneio.",
                    deferred=True,
                )
                return
            if len(event["participants"]) >= int(event["participant_limit"]):
                await send_ephemeral(
                    interaction,
                    "As vagas deste torneio já foram preenchidas.",
                    deferred=True,
                )
                return

            required_role_ids = [
                int(role_id) for role_id in event.get("required_role_ids", [])
            ]
            missing_required_roles = [
                role_id
                for role_id in required_role_ids
                if guild.get_role(role_id) is None
            ]
            if missing_required_roles:
                await send_ephemeral(
                    interaction,
                    "A configuração deste torneio inclui cargo(s) obrigatório(s) "
                    "que não existem mais. Avise a administração.",
                    deferred=True,
                )
                return

            missing_member_roles = member_missing_required_roles(
                member, required_role_ids
            )
            if missing_member_roles:
                role_mentions = ", ".join(
                    f"<@&{role_id}>" for role_id in missing_member_roles
                )
                await send_ephemeral(
                    interaction,
                    "Você precisa possuir todos estes cargos para se inscrever: "
                    f"{role_mentions}.",
                    deferred=True,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                return

            role = guild.get_role(int(event["role_id"]))
            if role is None:
                await send_ephemeral(
                    interaction,
                    "O cargo configurado para este torneio não existe mais. "
                    "Avise a administração.",
                    deferred=True,
                )
                return
            if not role.is_assignable():
                await send_ephemeral(
                    interaction,
                    "O bot não pode entregar o cargo configurado. Verifique a "
                    "permissão Gerenciar Cargos e a hierarquia dos cargos.",
                    deferred=True,
                )
                return

            try:
                await member.add_roles(role, reason="Inscrição em torneio")
            except discord.Forbidden:
                await send_ephemeral(
                    interaction,
                    "Não foi possível atribuir o cargo. Verifique as permissões "
                    "e a hierarquia do bot.",
                    deferred=deferred,
                )
                return
            except discord.HTTPException as error:
                await send_ephemeral(
                    interaction,
                    f"Não foi possível atribuir o cargo: {error}.",
                    deferred=deferred,
                )
                return

            event["participants"].append(member.id)
            button.disabled = (
                len(event["participants"]) >= int(event["participant_limit"])
            )
            save_data()
            await send_ephemeral(
                interaction,
                f"Inscrição confirmada! O cargo {role.mention} foi atribuído.",
                deferred=deferred,
            )

            channel = guild.get_channel(int(event["channel_id"]))
            if isinstance(channel, discord.TextChannel):
                await refresh_panel(channel, event)


def validate_image_url(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    url = value.strip()
    parsed = urlparse(url)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.netloc
        or not parsed.path.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp"))
    ):
        raise ValueError(
            "Use um link direto de imagem PNG, JPG, GIF ou WEBP."
        )
    return url


def validate_image_attachment(attachment: discord.Attachment | None) -> str | None:
    if attachment is None:
        return None
    extension = os.path.splitext(attachment.filename)[1].lower()
    if (
        extension not in (".png", ".jpg", ".jpeg", ".gif", ".webp")
        or not (attachment.content_type or "").startswith("image/")
    ):
        raise ValueError("Anexe uma imagem PNG, JPG, GIF ou WEBP.")
    return extension


def parse_color(value: str) -> int:
    cleaned = value.strip().removeprefix("#")
    if len(cleaned) != 6:
        raise ValueError("Informe uma cor hexadecimal com seis dígitos, como #5865F2.")
    try:
        return int(cleaned, 16)
    except ValueError as error:
        raise ValueError("A cor informada não é hexadecimal válida.") from error


def build_bracket(participant_ids: list[int]) -> list[tuple[int, list[str]]]:
    entrants = [f"<@{participant_id}>" for participant_id in participant_ids]
    random.shuffle(entrants)
    rounds = []
    match_number = 1

    while len(entrants) > 1:
        round_number = len(rounds) + 1
        matches = []
        next_round = []
        for index in range(0, len(entrants) - 1, 2):
            first, second = entrants[index : index + 2]
            matches.append(f"**Partida {match_number}:** {first} × {second}")
            next_round.append(f"Vencedor da partida {match_number}")
            match_number += 1
        if len(entrants) % 2:
            bye = entrants[-1]
            matches.append(f"**Vaga direta:** {bye}")
            next_round.append(bye)
        rounds.append((round_number, matches))
        entrants = next_round

    return rounds


def bracket_embeds(round_number: int, matches: list[str]) -> list[discord.Embed]:
    chunks = []
    current = []
    current_length = 0
    for match in matches:
        line_length = len(match) + (1 if current else 0)
        if current and current_length + line_length > 950:
            chunks.append(current)
            current = []
            current_length = 0
        current.append(match)
        current_length += len(match) + (1 if len(current) > 1 else 0)
    if current:
        chunks.append(current)

    embeds = []
    for page, lines in enumerate(chunks, start=1):
        embed = discord.Embed(
            title=f"🏆 Chaves do torneio • Rodada {round_number}",
            color=0x5865F2,
        )
        embed.description = "\n".join(lines)
        if len(chunks) > 1:
            embed.set_footer(text=f"Parte {page}/{len(chunks)}")
        embeds.append(embed)
    return embeds


class TournamentGroup(app_commands.Group):
    def __init__(self):
        super().__init__(name="torneio", description="Gerenciar campeonatos e inscrições")


def setup(bot, only_bot_owner) -> None:
    bot.add_view(TournamentSignupView())
    group = TournamentGroup()

    @group.command(
        name="criar",
        description="Publica um torneio com inscrições e cargos obrigatórios",
    )
    @app_commands.describe(
        canal="Canal onde o painel de inscrição será publicado",
        cargo="Cargo atribuído automaticamente aos inscritos",
        cargo_exigido_1="Primeiro cargo que o membro precisa possuir para se inscrever",
        cargo_exigido_2="Outro cargo obrigatório (opcional)",
        cargo_exigido_3="Outro cargo obrigatório (opcional)",
        cargo_exigido_4="Outro cargo obrigatório (opcional)",
        cargo_exigido_5="Outro cargo obrigatório (opcional)",
        vagas="Número máximo de participantes (de 2 a 256)",
        titulo="Título da embed",
        descricao="Descrição do torneio",
        cor="Cor hexadecimal da embed, por exemplo #5865F2",
        imagem_url="Link direto de imagem ou GIF (opcional)",
        arquivo_imagem="Envie uma imagem ou GIF do seu dispositivo (opcional)",
    )
    @app_commands.check(only_bot_owner)
    async def criar(
        interaction: discord.Interaction,
        canal: discord.TextChannel,
        cargo: discord.Role,
        vagas: app_commands.Range[int, 2, 256],
        titulo: str,
        descricao: str,
        cor: str = "5865F2",
        imagem_url: str | None = None,
        arquivo_imagem: discord.Attachment | None = None,
        cargo_exigido_1: discord.Role | None = None,
        cargo_exigido_2: discord.Role | None = None,
        cargo_exigido_3: discord.Role | None = None,
        cargo_exigido_4: discord.Role | None = None,
        cargo_exigido_5: discord.Role | None = None,
    ) -> None:
        deferred = await defer_ephemeral(interaction)
        if deferred is not True:
            return

        if interaction.guild is None:
            await send_ephemeral(
                interaction,
                "Este comando só pode ser usado dentro de um servidor.",
                deferred=True,
            )
            return
        if not titulo.strip() or len(titulo) > 256 or len(descricao) > 4096:
            await send_ephemeral(
                interaction,
                "O título deve ter de 1 a 256 caracteres e a descrição até 4096.",
                deferred=True,
            )
            return
        if not cargo.is_assignable():
            await send_ephemeral(
                interaction,
                "O bot não pode atribuir esse cargo. Verifique permissões e hierarquia.",
                deferred=True,
            )
            return
        required_roles = [
            required_role
            for required_role in (
                cargo_exigido_1,
                cargo_exigido_2,
                cargo_exigido_3,
                cargo_exigido_4,
                cargo_exigido_5,
            )
            if required_role is not None
        ]
        if any(
            required_role.id == interaction.guild.id
            for required_role in required_roles
        ):
            await send_ephemeral(
                interaction,
                "O cargo @everyone não pode ser usado como requisito.",
                deferred=True,
            )
            return
        required_role_ids = list(dict.fromkeys(role.id for role in required_roles))
        try:
            color_value = parse_color(cor)
            image_url = validate_image_url(imagem_url)
            image_extension = validate_image_attachment(arquivo_imagem)
            if imagem_url and arquivo_imagem:
                raise ValueError("Escolha imagem_url ou arquivo_imagem, não os dois.")
        except ValueError as error:
            await send_ephemeral(interaction, str(error), deferred=True)
            return

        image_file = (
            await arquivo_imagem.to_file(filename=f"torneio-imagem{image_extension}")
            if arquivo_imagem is not None and image_extension is not None
            else None
        )
        if image_file is not None:
            image_url = f"attachment://{image_file.filename}"

        event = {
            "guild_id": interaction.guild.id,
            "channel_id": canal.id,
            "message_id": None,
            "role_id": cargo.id,
            "required_role_ids": required_role_ids,
            "participant_limit": int(vagas),
            "participants": [],
            "status": "open",
            "title": titulo.strip(),
            "description": descricao,
            "color": color_value,
            "image_url": image_url,
            "bracket_message_ids": [],
        }
        if image_file is None:
            panel_message = await canal.send(
                embed=event_embed(event),
                view=signup_view(),
            )
        else:
            panel_message = await canal.send(
                embed=event_embed(event),
                view=signup_view(),
                file=image_file,
            )
        event["message_id"] = panel_message.id
        DATA["events"][str(panel_message.id)] = event
        save_data()
        await send_ephemeral(
            interaction,
            f"Torneio publicado em {canal.mention}. ID do painel: "
            f"`{panel_message.id}`. Use `/torneio embed` para ajustar a embed "
            "ou `/torneio chaves` para encerrar as inscrições e gerar as chaves.",
            deferred=deferred,
        )

    @group.command(
        name="listar",
        description="Lista os torneios com inscrições ativas neste servidor",
    )
    @app_commands.check(only_bot_owner)
    async def listar(interaction: discord.Interaction) -> None:
        deferred = await defer_ephemeral(interaction)
        if deferred is not True:
            return
        if interaction.guild is None:
            await send_ephemeral(
                interaction,
                "Este comando só pode ser usado dentro de um servidor.",
                deferred=deferred,
            )
            return

        pages = active_tournament_pages(interaction.guild.id)
        if not pages:
            await send_ephemeral(
                interaction,
                "Não há torneios com inscrições ativas neste servidor.",
                deferred=deferred,
            )
            return

        await send_ephemeral_pages(interaction, pages, deferred=deferred)

    @group.command(name="embed", description="Altera a embed de um torneio publicado")
    @app_commands.describe(
        painel_id="ID informado ao publicar o torneio",
        titulo="Novo título (opcional)",
        descricao="Nova descrição (opcional)",
        cor="Nova cor hexadecimal (opcional)",
        imagem_url="Novo link direto de imagem/GIF (opcional)",
        arquivo_imagem="Envie uma nova imagem ou GIF do seu dispositivo",
        remover_imagem="Marque para remover a imagem atual",
    )
    @app_commands.check(only_bot_owner)
    async def embed(
        interaction: discord.Interaction,
        painel_id: str,
        titulo: str | None = None,
        descricao: str | None = None,
        cor: str | None = None,
        imagem_url: str | None = None,
        arquivo_imagem: discord.Attachment | None = None,
        remover_imagem: bool = False,
    ) -> None:
        deferred = await defer_ephemeral(interaction)
        if deferred is not True:
            return

        if interaction.guild is None:
            await send_ephemeral(
                interaction,
                "Este comando só pode ser usado dentro de um servidor.",
                deferred=deferred,
            )
            return
        event = get_event(painel_id)
        if event is None or int(event["guild_id"]) != interaction.guild.id:
            await send_ephemeral(
                interaction,
                "Não encontrei esse torneio neste servidor.",
                deferred=deferred,
            )
            return
        if (
            all(
                value is None
                for value in (titulo, descricao, cor, imagem_url, arquivo_imagem)
            )
            and not remover_imagem
        ):
            await send_ephemeral(
                interaction,
                "Informe ao menos uma alteração para a embed.",
                deferred=deferred,
            )
            return
        if titulo is not None and (not titulo.strip() or len(titulo) > 256):
            await send_ephemeral(
                interaction,
                "O título deve ter de 1 a 256 caracteres.",
                deferred=deferred,
            )
            return
        if descricao is not None and len(descricao) > 4096:
            await send_ephemeral(
                interaction,
                "A descrição deve ter até 4096 caracteres.",
                deferred=deferred,
            )
            return
        try:
            color_value = parse_color(cor) if cor is not None else None
            image_value = validate_image_url(imagem_url) if imagem_url is not None else None
            image_extension = validate_image_attachment(arquivo_imagem)
            if imagem_url and arquivo_imagem:
                raise ValueError("Escolha imagem_url ou arquivo_imagem, não os dois.")
            if arquivo_imagem and remover_imagem:
                raise ValueError("Não é possível enviar uma imagem e removê-la ao mesmo tempo.")
        except ValueError as error:
            await send_ephemeral(interaction, str(error), deferred=deferred)
            return

        image_file = (
            await arquivo_imagem.to_file(filename=f"torneio-imagem{image_extension}")
            if arquivo_imagem is not None and image_extension is not None
            else None
        )
        if titulo is not None:
            event["title"] = titulo.strip()
        if descricao is not None:
            event["description"] = descricao
        if color_value is not None:
            event["color"] = color_value
        if imagem_url is not None:
            event["image_url"] = image_value
        elif arquivo_imagem is not None and image_extension is not None:
            event["image_url"] = f"attachment://{image_file.filename}"
        elif remover_imagem:
            event["image_url"] = None
        image_changed = imagem_url is not None or arquivo_imagem is not None or remover_imagem
        save_data()

        channel = interaction.guild.get_channel(int(event["channel_id"]))
        if not isinstance(channel, discord.TextChannel):
            await send_ephemeral(
                interaction,
                "O canal do painel não está disponível. A configuração foi salva.",
                deferred=deferred,
            )
            return
        await refresh_panel(
            channel,
            event,
            attachments=([image_file] if image_file is not None else [])
            if image_changed
            else None,
        )
        await send_ephemeral(
            interaction, "Embed do torneio atualizada.", deferred=deferred
        )

    @group.command(name="chaves", description="Encerra inscrições e gera as chaves")
    @app_commands.describe(painel_id="ID informado ao publicar o torneio")
    @app_commands.check(only_bot_owner)
    async def chaves(interaction: discord.Interaction, painel_id: str) -> None:
        deferred = await defer_ephemeral(interaction)
        if deferred is not True:
            return

        guild = interaction.guild
        if guild is None:
            await send_ephemeral(
                interaction,
                "Este comando só pode ser usado dentro de um servidor.",
                deferred=True,
            )
            return
        event_key = painel_id.strip()
        event = get_event(event_key)
        if event is None or int(event["guild_id"]) != guild.id:
            await send_ephemeral(
                interaction,
                "Não encontrei esse torneio neste servidor.",
                deferred=True,
            )
            return

        lock = _EVENT_LOCKS.setdefault(event_key, asyncio.Lock())
        async with lock:
            if event["status"] != "open":
                await send_ephemeral(
                    interaction,
                    "As inscrições deste torneio já foram encerradas.",
                    deferred=True,
                )
                return
            participants = list(event["participants"])
            if len(participants) < 2:
                await send_ephemeral(
                    interaction,
                    "São necessários pelo menos dois inscritos para gerar as chaves.",
                    deferred=True,
                )
                return
            channel = guild.get_channel(int(event["channel_id"]))
            if not isinstance(channel, discord.TextChannel):
                await send_ephemeral(
                    interaction,
                    "O canal do torneio não está disponível.",
                    deferred=True,
                )
                return

            rounds = build_bracket(participants)
            event["status"] = "closed"
            save_data()
            await refresh_panel(channel, event)
            posted = 0
            for round_number, matches in rounds:
                for bracket_embed in bracket_embeds(round_number, matches):
                    bracket_message = await channel.send(embed=bracket_embed)
                    event["bracket_message_ids"].append(bracket_message.id)
                    posted += 1
                    save_data()
            await send_ephemeral(
                interaction,
                f"Inscrições encerradas e chaves publicadas em {channel.mention} "
                f"({posted} embed(s), {len(participants)} participantes).",
                deferred=deferred,
            )

    bot.tree.add_command(group)
