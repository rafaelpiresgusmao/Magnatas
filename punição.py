"""Registro de punições da equipe com anexos de evidência."""

import json
import logging
import os
import re
import secrets
import time

import discord
from discord import app_commands


DATA_FILE = "punicoes.json"
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".webm", ".m4v"}
LOGGER = logging.getLogger(__name__)
WIZARDS: dict[str, dict] = {}
WIZARD_TIMEOUT = 15 * 60


def load_data() -> dict:
    if not os.path.exists(DATA_FILE):
        return {"guilds": {}}
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)
    except json.JSONDecodeError as error:
        raise ValueError(f"O arquivo {DATA_FILE} contém JSON inválido.") from error
    data.setdefault("guilds", {})
    return data


DATA = load_data()


def save_data() -> None:
    with open(DATA_FILE, "w", encoding="utf-8") as file:
        json.dump(DATA, file, ensure_ascii=False, indent=2)


def get_guild_config(guild_id: int) -> dict:
    return DATA["guilds"].setdefault(str(guild_id), {"log_channel_id": None})


def classify_evidence(attachment: discord.Attachment) -> str:
    extension = os.path.splitext(attachment.filename)[1].lower()
    content_type = (attachment.content_type or "").lower()

    if extension in IMAGE_EXTENSIONS:
        if content_type and content_type.startswith("video/"):
            raise ValueError(f"`{attachment.filename}` não parece ser uma foto.")
        return "image"
    if extension in VIDEO_EXTENSIONS:
        if content_type and content_type.startswith("image/"):
            raise ValueError(f"`{attachment.filename}` não parece ser um vídeo.")
        return "video"
    raise ValueError(
        f"`{attachment.filename}` não é uma foto ou vídeo suportado. "
        "Fotos: PNG, JPG, GIF ou WEBP; vídeos: MP4, MOV, WEBM ou M4V."
    )


def validate_evidence(
    attachments: list[discord.Attachment | None],
) -> list[tuple[str, discord.Attachment]]:
    classified = []
    image_count = 0
    video_count = 0
    for attachment in attachments:
        if attachment is None:
            continue
        kind = classify_evidence(attachment)
        if kind == "image":
            image_count += 1
        else:
            video_count += 1
        classified.append((kind, attachment))

    if image_count > 5 or video_count > 1:
        raise ValueError("O limite é de até 5 fotos e 1 vídeo por registro.")
    return classified


def safe_filename(index: int, attachment: discord.Attachment) -> str:
    basename = os.path.basename(attachment.filename)
    sanitized = re.sub(r"[^a-zA-Z0-9._-]", "_", basename)[:100]
    return f"prova_{index}_{sanitized}"


def get_wizard(
    interaction: discord.Interaction,
    wizard_id: str,
) -> dict | None:
    wizard = WIZARDS.get(wizard_id)
    if wizard is None:
        return None
    if wizard["expires_at"] < time.monotonic():
        WIZARDS.pop(wizard_id, None)
        return None
    if (
        interaction.guild is None
        or interaction.guild.id != wizard["guild_id"]
        or interaction.user.id != wizard["staff_id"]
    ):
        return None
    return wizard


def refresh_wizard_timeout(wizard: dict) -> None:
    wizard["expires_at"] = time.monotonic() + WIZARD_TIMEOUT


class WizardCancelButton(discord.ui.Button):
    def __init__(self, wizard_id: str):
        super().__init__(
            label="Cancelar registro",
            style=discord.ButtonStyle.danger,
            emoji="✖️",
        )
        self.wizard_id = wizard_id

    async def callback(self, interaction: discord.Interaction) -> None:
        wizard = get_wizard(interaction, self.wizard_id)
        if wizard is None:
            await interaction.response.send_message(
                "Este formulário expirou ou não pertence a você. Inicie outro registro.",
                ephemeral=True,
            )
            return
        WIZARDS.pop(self.wizard_id, None)
        await interaction.response.edit_message(
            content="Registro de punição cancelado.",
            view=None,
        )


class WizardContinueButton(discord.ui.Button):
    def __init__(self, wizard_id: str, next_step: str):
        label = "Informar motivo" if next_step == "reason" else "Enviar provas"
        super().__init__(
            label=label,
            style=discord.ButtonStyle.primary,
            emoji="➡️",
        )
        self.wizard_id = wizard_id
        self.next_step = next_step

    async def callback(self, interaction: discord.Interaction) -> None:
        wizard = get_wizard(interaction, self.wizard_id)
        if wizard is None or wizard.get("stage") != self.next_step:
            await interaction.response.send_message(
                "Esta etapa expirou ou já foi enviada. Inicie outro registro se necessário.",
                ephemeral=True,
            )
            return
        wizard["stage"] = f"{self.next_step}_modal"
        refresh_wizard_timeout(wizard)
        if self.next_step == "reason":
            await interaction.response.send_modal(PunishmentReasonModal(self.wizard_id))
        else:
            await interaction.response.send_modal(PunishmentEvidenceModal(self.wizard_id))


class WizardStepView(discord.ui.View):
    def __init__(self, wizard_id: str, next_step: str):
        super().__init__(timeout=WIZARD_TIMEOUT)
        self.add_item(WizardContinueButton(wizard_id, next_step))
        self.add_item(WizardCancelButton(wizard_id))


class PunishmentMemberModal(discord.ui.Modal, title="Registrar punição • membro"):
    def __init__(self, wizard_id: str):
        super().__init__(timeout=WIZARD_TIMEOUT)
        self.wizard_id = wizard_id
        self.member_id_field = discord.ui.TextInput(
            label="ID do membro",
            placeholder="Digite o ID numérico do membro",
            min_length=17,
            max_length=20,
        )
        self.duration_field = discord.ui.TextInput(
            label="Tempo da punição",
            placeholder="Ex.: 7 dias, 30 dias, permanente ou não se aplica",
            max_length=100,
        )
        self.add_item(self.member_id_field)
        self.add_item(self.duration_field)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        wizard = get_wizard(interaction, self.wizard_id)
        if (
            wizard is None
            or wizard.get("stage") != "member"
            or interaction.guild is None
        ):
            await interaction.response.send_message(
                "Este formulário expirou ou não pertence a você. Inicie outro registro.",
                ephemeral=True,
            )
            return

        value = self.member_id_field.value.strip()
        if not value.isdigit():
            await interaction.response.send_message(
                "O ID deve conter apenas números. Inicie outro registro e tente novamente.",
                ephemeral=True,
            )
            WIZARDS.pop(self.wizard_id, None)
            return

        duration = self.duration_field.value.strip()
        if not duration:
            await interaction.response.send_message(
                "O tempo da punição não pode ficar vazio. Inicie outro registro e tente novamente.",
                ephemeral=True,
            )
            WIZARDS.pop(self.wizard_id, None)
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            member = await interaction.guild.fetch_member(int(value))
        except discord.NotFound:
            await interaction.followup.send(
                "Não encontrei esse membro neste servidor. Inicie outro registro.",
                ephemeral=True,
            )
            WIZARDS.pop(self.wizard_id, None)
            return
        except discord.Forbidden:
            await interaction.followup.send(
                "Não tenho permissão para consultar esse membro.",
                ephemeral=True,
            )
            WIZARDS.pop(self.wizard_id, None)
            return
        except discord.HTTPException:
            LOGGER.exception("Falha ao consultar o membro %s.", value)
            await interaction.followup.send(
                "O Discord não conseguiu consultar o membro agora. Tente novamente.",
                ephemeral=True,
            )
            WIZARDS.pop(self.wizard_id, None)
            return

        wizard["target_id"] = member.id
        wizard["duration"] = duration
        wizard["stage"] = "reason"
        refresh_wizard_timeout(wizard)
        await interaction.followup.send(
            f"Membro selecionado: {member.mention} (`{member.id}`). "
            "Tempo informado. Clique para informar o motivo da punição.",
            view=WizardStepView(self.wizard_id, "reason"),
            ephemeral=True,
        )


class PunishmentReasonModal(discord.ui.Modal, title="Registrar punição • motivo"):
    def __init__(self, wizard_id: str):
        super().__init__(timeout=WIZARD_TIMEOUT)
        self.wizard_id = wizard_id
        self.reason_field = discord.ui.TextInput(
            label="Motivo da punição",
            placeholder="Descreva o motivo da punição",
            style=discord.TextStyle.paragraph,
            max_length=3000,
        )
        self.add_item(self.reason_field)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        wizard = get_wizard(interaction, self.wizard_id)
        if wizard is None or wizard.get("stage") != "reason_modal":
            await interaction.response.send_message(
                "Este formulário expirou ou não pertence a você. Inicie outro registro.",
                ephemeral=True,
            )
            return
        reason = self.reason_field.value.strip()
        if not reason:
            await interaction.response.send_message(
                "O motivo não pode ficar vazio. Inicie outro registro e tente novamente.",
                ephemeral=True,
            )
            WIZARDS.pop(self.wizard_id, None)
            return

        wizard["reason"] = reason
        wizard["stage"] = "evidence"
        refresh_wizard_timeout(wizard)
        await interaction.response.send_message(
            "Motivo registrado. Clique abaixo para abrir o campo "
            "de envio das provas (até 5 fotos e 1 vídeo).",
            view=WizardStepView(self.wizard_id, "evidence"),
            ephemeral=True,
        )


class PunishmentEvidenceModal(discord.ui.Modal, title="Registrar punição • provas"):
    def __init__(self, wizard_id: str):
        super().__init__(timeout=WIZARD_TIMEOUT)
        self.wizard_id = wizard_id
        self.evidence_field = discord.ui.FileUpload(
            required=False,
            min_values=0,
            max_values=6,
        )
        self.add_item(
            discord.ui.Label(
                text="Fotos e vídeos",
                component=self.evidence_field,
                description="Envie até 5 fotos e 1 vídeo.",
            )
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        wizard = get_wizard(interaction, self.wizard_id)
        if wizard is None or wizard.get("stage") != "evidence_modal":
            await interaction.response.send_message(
                "Este formulário expirou ou não pertence a você. Inicie outro registro.",
                ephemeral=True,
            )
            return

        try:
            classified = validate_evidence(self.evidence_field.values)
        except ValueError as error:
            await interaction.response.send_message(
                f"{error} Inicie outro registro para enviar as provas novamente.",
                ephemeral=True,
            )
            WIZARDS.pop(self.wizard_id, None)
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        guild = interaction.guild
        if guild is None:
            WIZARDS.pop(self.wizard_id, None)
            await interaction.followup.send(
                "Este formulário só pode ser usado dentro do servidor.",
                ephemeral=True,
            )
            return

        channel = guild.get_channel(int(wizard["channel_id"]))
        if not isinstance(channel, discord.TextChannel):
            WIZARDS.pop(self.wizard_id, None)
            await interaction.followup.send(
                "O canal de registros não está disponível. Peça ao administrador "
                "para configurá-lo novamente.",
                ephemeral=True,
            )
            return
        target = guild.get_member(int(wizard["target_id"]))
        if target is None:
            try:
                target = await guild.fetch_member(int(wizard["target_id"]))
            except discord.NotFound:
                WIZARDS.pop(self.wizard_id, None)
                await interaction.followup.send(
                    "O membro não está mais disponível neste servidor.",
                    ephemeral=True,
                )
                return

        evidence_files: list[tuple[str, discord.File]] = []
        try:
            for index, (kind, attachment) in enumerate(classified, start=1):
                file = await attachment.to_file(
                    filename=safe_filename(index, attachment)
                )
                evidence_files.append((kind, file))
        except discord.HTTPException:
            LOGGER.exception(
                "Falha ao baixar provas do registro de punição no servidor %s.",
                guild.id,
            )
            WIZARDS.pop(self.wizard_id, None)
            await interaction.followup.send(
                "Não consegui obter um dos arquivos de prova. Inicie o registro novamente.",
                ephemeral=True,
            )
            return

        embed = build_punishment_embed(
            guild,
            target,
            interaction.user,
            wizard["reason"],
            wizard["duration"],
            evidence_files,
        )
        send_kwargs = {}
        if evidence_files:
            send_kwargs["files"] = [file for _, file in evidence_files]
        try:
            log_message = await channel.send(
                embed=embed,
                allowed_mentions=discord.AllowedMentions.none(),
                **send_kwargs,
            )
        except discord.Forbidden:
            WIZARDS.pop(self.wizard_id, None)
            LOGGER.exception("Sem permissão para registrar punição no canal %s.", channel.id)
            await interaction.followup.send(
                "Não tenho permissão para enviar o registro e as provas ao canal configurado.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            WIZARDS.pop(self.wizard_id, None)
            LOGGER.exception(
                "Falha ao enviar registro de punição para o canal %s.",
                channel.id,
            )
            await interaction.followup.send(
                "O Discord não aceitou o registro ou os anexos. Verifique o tamanho "
                "dos arquivos e tente novamente.",
                ephemeral=True,
            )
            return

        WIZARDS.pop(self.wizard_id, None)
        await interaction.followup.send(
            f"Punição de {target.mention} registrada em {channel.mention}. "
            f"[Abrir registro]({log_message.jump_url})",
            ephemeral=True,
        )


def build_punishment_embed(
    guild: discord.Guild,
    target: discord.Member,
    staff: discord.Member,
    reason: str,
    duration: str,
    evidence: list[tuple[str, discord.File]],
) -> discord.Embed:
    embed = discord.Embed(
        title="📋 Registro de punição",
        description=reason,
        color=0xE74C3C,
        timestamp=discord.utils.utcnow(),
    )
    embed.add_field(
        name="Membro punido",
        value=f"{target.mention}\n`{target.id}`",
        inline=True,
    )
    embed.add_field(name="Registrado por", value=staff.mention, inline=True)
    embed.add_field(name="Tempo aplicado", value=duration, inline=True)
    if evidence:
        evidence_lines = []
        for kind, file in evidence:
            label = "Foto" if kind == "image" else "Vídeo"
            evidence_lines.append(f"• {label}: `{file.filename}`")
        embed.add_field(
            name=f"Provas ({len(evidence)})",
            value="\n".join(evidence_lines),
            inline=False,
        )
        first_image = next(
            (file for kind, file in evidence if kind == "image"),
            None,
        )
        if first_image is not None:
            embed.set_image(url=f"attachment://{first_image.filename}")
    embed.set_footer(text=f"{guild.name} • ID do servidor: {guild.id}")
    return embed


def setup(bot, only_bot_owner) -> None:
    @bot.tree.command(
        name="configurar-canal-punicoes",
        description="Define o canal privado para os registros de punições",
    )
    @app_commands.describe(canal="Canal onde os registros e provas serão enviados")
    @app_commands.check(only_bot_owner)
    async def configurar_canal_punicoes(
        interaction: discord.Interaction,
        canal: discord.TextChannel,
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message(
                "Este comando só pode ser usado dentro de um servidor.",
                ephemeral=True,
            )
            return

        config = get_guild_config(interaction.guild.id)
        config["log_channel_id"] = canal.id
        save_data()
        await interaction.response.send_message(
            f"Canal de registros de punições configurado para {canal.mention}.",
            ephemeral=True,
        )

    async def staff_can_register(interaction: discord.Interaction) -> bool:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            return False
        member = interaction.user
        permissions = member.guild_permissions
        return bool(
            member.id == interaction.guild.owner_id
            or permissions.administrator
            or permissions.manage_messages
            or permissions.moderate_members
            or await bot.is_owner(member)
        )

    @bot.tree.command(
        name="registrar-punicao",
        description="Inicia o formulário para registrar uma punição",
    )
    @app_commands.check(staff_can_register)
    async def registrar_punicao(interaction: discord.Interaction) -> None:
        guild = interaction.guild
        staff = interaction.user
        if guild is None or not isinstance(staff, discord.Member):
            await interaction.response.send_message(
                "Este comando só pode ser usado dentro de um servidor.",
                ephemeral=True,
            )
            return

        channel_id = get_guild_config(guild.id).get("log_channel_id")
        if channel_id is None:
            await interaction.response.send_message(
                "O canal de registros ainda não foi configurado. "
                "Peça ao administrador para usar `/configurar-canal-punicoes`.",
                ephemeral=True,
            )
            return
        channel = guild.get_channel(int(channel_id))
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message(
                "O canal configurado para os registros não está disponível. "
                "Peça ao administrador para configurá-lo novamente.",
                ephemeral=True,
            )
            return

        wizard_id = secrets.token_urlsafe(12)
        WIZARDS[wizard_id] = {
            "guild_id": guild.id,
            "staff_id": staff.id,
            "channel_id": int(channel_id),
            "stage": "member",
            "expires_at": time.monotonic() + WIZARD_TIMEOUT,
        }
        await interaction.response.send_modal(
            PunishmentMemberModal(wizard_id)
        )
