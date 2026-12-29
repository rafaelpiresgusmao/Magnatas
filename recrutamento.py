"""Sistema configurável de recrutamento para servidores Discord."""

import json
import logging
import os
import re

import discord
from discord import app_commands


DATA_FILE = "recrutamentos.json"
LOGGER = logging.getLogger(__name__)


def load_data() -> dict:
    if not os.path.exists(DATA_FILE):
        return {"guilds": {}, "applications": {}}
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)
    except (json.JSONDecodeError, OSError):
        LOGGER.exception("Não foi possível carregar as configurações de recrutamento.")
        return {"guilds": {}, "applications": {}}
    if not isinstance(data, dict):
        LOGGER.error("O arquivo de recrutamento não contém um objeto JSON.")
        return {"guilds": {}, "applications": {}}
    data.setdefault("guilds", {})
    data.setdefault("applications", {})
    if not isinstance(data["applications"], dict):
        LOGGER.error("A lista de recrutamentos enviados está inválida.")
        data["applications"] = {}
    return data


def save_data() -> None:
    with open(DATA_FILE, "w", encoding="utf-8") as file:
        json.dump(DATA, file, ensure_ascii=False, indent=2)


DATA = load_data()
APPROVAL_BOT = None


def get_guild_config(guild_id: int) -> dict:
    config = DATA["guilds"].setdefault(
        str(guild_id),
        {
            "title": "Recrutamento",
            "description": "Clique no botão abaixo para responder às perguntas e se candidatar.",
            "color": 0x5865F2,
            "image_url": "",
            "questions": [],
            "panel_channel_id": None,
            "panel_message_id": None,
            "results_channel_id": None,
            "notification_role_id": None,
            "approval_role_id": None,
        },
    )
    config.setdefault("title", "Recrutamento")
    config.setdefault(
        "description",
        "Clique no botão abaixo para responder às perguntas e se candidatar.",
    )
    config.setdefault("color", 0x5865F2)
    config.setdefault("image_url", "")
    config.setdefault("questions", [])
    config.setdefault("panel_channel_id", None)
    config.setdefault("panel_message_id", None)
    config.setdefault("results_channel_id", None)
    config.setdefault("notification_role_id", None)
    config.setdefault("approval_role_id", None)
    return config


def config_embed(guild: discord.Guild, config: dict) -> discord.Embed:
    panel_channel = (
        guild.get_channel(config["panel_channel_id"])
        if config["panel_channel_id"]
        else None
    )
    results_channel = (
        guild.get_channel(config["results_channel_id"])
        if config["results_channel_id"]
        else None
    )
    role = (
        guild.get_role(config["notification_role_id"])
        if config["notification_role_id"]
        else None
    )
    approval_role = (
        guild.get_role(config["approval_role_id"])
        if config["approval_role_id"]
        else None
    )
    questions = config["questions"]
    preview = "\n".join(
        f"**{index}.** {question[:100]}"
        for index, question in enumerate(questions[:10], start=1)
    ) or "Nenhuma pergunta adicionada."
    if len(questions) > 10:
        preview += f"\n… e mais {len(questions) - 10} pergunta(s)."

    embed = discord.Embed(
        title="Configuração do recrutamento",
        description=(
            "Edite o painel, selecione os canais e configure quantas perguntas forem necessárias.\n\n"
            f"**Título:** {config['title']}\n"
            f"**Texto:** {config['description'][:500]}\n"
            f"**Imagem:** {'Configurada' if config['image_url'] else 'Não configurada'}\n"
            f"**Canal do painel:** {panel_channel.mention if panel_channel else 'Não configurado'}\n"
            f"**Canal dos recrutamentos:** {results_channel.mention if results_channel else 'Não configurado'}\n"
            f"**Cargo notificado:** {role.mention if role else 'Não configurado'}\n"
            f"**Cargo atribuído ao aprovar:** {approval_role.mention if approval_role else 'Não configurado'}\n"
            f"**Perguntas ({len(questions)}):**\n{preview}"
        ),
        color=config["color"],
    )
    embed.set_footer(
        text="O painel só poderá ser publicado depois de configurar os canais e adicionar perguntas."
    )
    return embed


def panel_embed(config: dict) -> discord.Embed:
    embed = discord.Embed(
        title=config["title"],
        description=config["description"],
        color=config["color"],
    )
    if config["image_url"]:
        embed.set_image(url=config["image_url"])
    return embed


async def show_config(
    interaction: discord.Interaction, notice: str | None = None
) -> None:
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
        view=RecruitmentConfigView(),
        ephemeral=True,
    )


class RecruitmentConfigModal(discord.ui.Modal, title="Editar painel de recrutamento"):
    title_input = discord.ui.TextInput(label="Título", max_length=256)
    description_input = discord.ui.TextInput(
        label="Texto do painel",
        style=discord.TextStyle.paragraph,
        max_length=4000,
    )
    color_input = discord.ui.TextInput(
        label="Cor hexadecimal sem #",
        max_length=6,
    )
    image_input = discord.ui.TextInput(
        label="URL da imagem (opcional)",
        placeholder="https://exemplo.com/imagem.png",
        required=False,
        max_length=1000,
    )

    def __init__(self, guild_id: int):
        super().__init__()
        self.guild_id = guild_id
        config = get_guild_config(guild_id)
        self.title_input.default = config["title"]
        self.description_input.default = config["description"]
        self.color_input.default = f"{config['color']:06X}"
        self.image_input.default = config["image_url"]

    async def on_submit(self, interaction: discord.Interaction) -> None:
        color_text = str(self.color_input.value).strip().lstrip("#")
        if not re.fullmatch(r"[0-9a-fA-F]{6}", color_text):
            await interaction.response.send_message(
                "A cor precisa ter exatamente 6 caracteres hexadecimais.",
                ephemeral=True,
            )
            return

        image_url = str(self.image_input.value).strip()
        if image_url and not image_url.startswith(("http://", "https://")):
            await interaction.response.send_message(
                "A imagem precisa ser um link começando com http:// ou https://.",
                ephemeral=True,
            )
            return

        config = get_guild_config(self.guild_id)
        config["title"] = str(self.title_input.value).strip()
        config["description"] = str(self.description_input.value).strip()
        config["color"] = int(color_text, 16)
        config["image_url"] = image_url
        save_data()
        await show_config(interaction, "Configuração do painel salva.")


class ChannelsConfigModal(discord.ui.Modal, title="Configurar canais"):
    panel_channel_id = discord.ui.TextInput(
        label="ID do canal onde publicar o painel",
        placeholder="Deixe vazio para desconfigurar",
        required=False,
        max_length=25,
    )
    results_channel_id = discord.ui.TextInput(
        label="ID do canal para receber recrutamentos",
        placeholder="Deixe vazio para desconfigurar",
        required=False,
        max_length=25,
    )

    def __init__(self, guild_id: int):
        super().__init__()
        self.guild_id = guild_id
        config = get_guild_config(guild_id)
        self.panel_channel_id.default = str(config["panel_channel_id"] or "")
        self.results_channel_id.default = str(config["results_channel_id"] or "")

    async def on_submit(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message(
                "Este recrutamento só pode ser configurado em um servidor.",
                ephemeral=True,
            )
            return

        channels = {}
        for key, text_input in (
            ("panel_channel_id", self.panel_channel_id),
            ("results_channel_id", self.results_channel_id),
        ):
            value = str(text_input.value).strip()
            if not value:
                channels[key] = None
                continue
            if not value.isdecimal():
                await interaction.response.send_message(
                    "Os IDs dos canais devem conter apenas números.",
                    ephemeral=True,
                )
                return
            channel = guild.get_channel(int(value))
            if not isinstance(channel, discord.TextChannel):
                await interaction.response.send_message(
                    f"Não encontrei um canal de texto válido para o ID `{value}` neste servidor.",
                    ephemeral=True,
                )
                return
            channels[key] = channel.id

        config = get_guild_config(self.guild_id)
        if config["panel_channel_id"] != channels["panel_channel_id"]:
            config["panel_message_id"] = None
        config.update(channels)
        save_data()
        await show_config(interaction, "Canais atualizados.")


class AddQuestionModal(discord.ui.Modal, title="Adicionar pergunta"):
    question_input = discord.ui.TextInput(
        label="Pergunta",
        placeholder="Escreva uma pergunta para os candidatos",
        style=discord.TextStyle.paragraph,
        max_length=200,
    )

    def __init__(self, guild_id: int):
        super().__init__()
        self.guild_id = guild_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        question = str(self.question_input.value).strip()
        if not question:
            await interaction.response.send_message(
                "A pergunta não pode ficar vazia.",
                ephemeral=True,
            )
            return
        get_guild_config(self.guild_id)["questions"].append(question)
        save_data()
        await show_config(interaction, "Pergunta adicionada.")


class RemoveQuestionModal(discord.ui.Modal, title="Remover pergunta"):
    question_number = discord.ui.TextInput(
        label="Número da pergunta",
        placeholder="Exemplo: 2",
        max_length=10,
    )

    def __init__(self, guild_id: int):
        super().__init__()
        self.guild_id = guild_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        config = get_guild_config(self.guild_id)
        value = str(self.question_number.value).strip()
        if not value.isdecimal() or not 1 <= int(value) <= len(config["questions"]):
            await interaction.response.send_message(
                "Informe o número de uma pergunta existente.",
                ephemeral=True,
            )
            return
        removed = config["questions"].pop(int(value) - 1)
        save_data()
        await show_config(interaction, f"Pergunta removida: {removed}")


class RecruitmentRoleSelectView(discord.ui.View):
    def __init__(self, guild_id: int):
        super().__init__(timeout=120)
        self.guild_id = guild_id

    @discord.ui.select(
        cls=discord.ui.RoleSelect,
        placeholder="Selecione o cargo que será notificado...",
    )
    async def role_select(
        self,
        interaction: discord.Interaction,
        select: discord.ui.RoleSelect,
    ) -> None:
        role = select.values[0]
        if role.is_default():
            await interaction.response.send_message(
                "O cargo @everyone não pode ser usado para notificações de recrutamento.",
                ephemeral=True,
            )
            return
        config = get_guild_config(self.guild_id)
        config["notification_role_id"] = role.id
        save_data()
        await interaction.response.send_message(
            f"As novas candidaturas notificarão {role.mention}.",
            ephemeral=True,
        )

    @discord.ui.button(
        label="Remover cargo",
        style=discord.ButtonStyle.secondary,
        row=1,
    )
    async def clear_role(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        config = get_guild_config(self.guild_id)
        config["notification_role_id"] = None
        save_data()
        await interaction.response.send_message(
            "A notificação por cargo foi removida.",
            ephemeral=True,
        )


class RecruitmentApprovalRoleSelectView(discord.ui.View):
    def __init__(self, guild_id: int):
        super().__init__(timeout=120)
        self.guild_id = guild_id

    @discord.ui.select(
        cls=discord.ui.RoleSelect,
        placeholder="Selecione o cargo dado aos aprovados...",
    )
    async def role_select(
        self,
        interaction: discord.Interaction,
        select: discord.ui.RoleSelect,
    ) -> None:
        role = select.values[0]
        if role.is_default() or not role.is_assignable():
            await interaction.response.send_message(
                "Escolha um cargo que o bot possa atribuir e que não seja @everyone.",
                ephemeral=True,
            )
            return
        config = get_guild_config(self.guild_id)
        config["approval_role_id"] = role.id
        save_data()
        await interaction.response.send_message(
            f"O cargo {role.mention} será atribuído quando um recrutamento for aprovado.",
            ephemeral=True,
        )

    @discord.ui.button(
        label="Remover cargo",
        style=discord.ButtonStyle.secondary,
        row=1,
    )
    async def clear_role(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        config = get_guild_config(self.guild_id)
        config["approval_role_id"] = None
        save_data()
        await interaction.response.send_message(
            "O cargo automático após aprovação foi removido.",
            ephemeral=True,
        )


class RecruitmentConfigView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=300)

    @discord.ui.button(
        label="Editar texto e imagem",
        style=discord.ButtonStyle.primary,
        row=0,
    )
    async def edit_panel(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message(
                "Este botão só pode ser usado em um servidor.",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(
            RecruitmentConfigModal(interaction.guild.id)
        )

    @discord.ui.button(
        label="Configurar canais",
        style=discord.ButtonStyle.secondary,
        row=0,
    )
    async def configure_channels(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message(
                "Este botão só pode ser usado em um servidor.",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(ChannelsConfigModal(interaction.guild.id))

    @discord.ui.button(
        label="Adicionar pergunta",
        style=discord.ButtonStyle.success,
        row=0,
    )
    async def add_question(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message(
                "Este botão só pode ser usado em um servidor.",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(AddQuestionModal(interaction.guild.id))

    @discord.ui.button(
        label="Remover pergunta",
        style=discord.ButtonStyle.danger,
        row=1,
    )
    async def remove_question(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message(
                "Este botão só pode ser usado em um servidor.",
                ephemeral=True,
            )
            return
        if not get_guild_config(interaction.guild.id)["questions"]:
            await interaction.response.send_message(
                "Ainda não há perguntas para remover.",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(
            RemoveQuestionModal(interaction.guild.id)
        )

    @discord.ui.button(
        label="Cargo notificado",
        style=discord.ButtonStyle.secondary,
        row=1,
    )
    async def configure_role(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message(
                "Este botão só pode ser usado em um servidor.",
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            "Selecione o cargo que será mencionado quando chegar um recrutamento:",
            view=RecruitmentRoleSelectView(interaction.guild.id),
            ephemeral=True,
        )

    @discord.ui.button(
        label="Publicar painel",
        style=discord.ButtonStyle.success,
        row=1,
    )
    async def publish_panel(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message(
                "Este botão só pode ser usado em um servidor.",
                ephemeral=True,
            )
            return
        config = get_guild_config(guild.id)
        if not config["questions"]:
            await interaction.response.send_message(
                "Adicione pelo menos uma pergunta antes de publicar.",
                ephemeral=True,
            )
            return
        if not config["panel_channel_id"] or not config["results_channel_id"]:
            await interaction.response.send_message(
                "Configure o canal do painel e o canal que receberá os recrutamentos antes de publicar.",
                ephemeral=True,
            )
            return

        channel = guild.get_channel(config["panel_channel_id"])
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message(
                "O canal do painel não está disponível.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        try:
            panel_message = None
            if config["panel_message_id"]:
                try:
                    panel_message = await channel.fetch_message(
                        config["panel_message_id"]
                    )
                except discord.NotFound:
                    panel_message = None
            if panel_message is None:
                panel_message = await channel.send(
                    embed=panel_embed(config),
                    view=RecruitmentApplicationView(),
                )
            else:
                await panel_message.edit(
                    embed=panel_embed(config),
                    view=RecruitmentApplicationView(),
                )
        except discord.Forbidden:
            await interaction.followup.send(
                "Não tenho permissão para enviar ou editar mensagens no canal do painel.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            LOGGER.exception(
                "Falha ao publicar painel de recrutamento no servidor %s.",
                guild.id,
            )
            await interaction.followup.send(
                "O Discord não conseguiu publicar o painel. Tente novamente.",
                ephemeral=True,
            )
            return

        config["panel_message_id"] = panel_message.id
        save_data()
        await interaction.followup.send(
            f"Painel publicado em {channel.mention}.",
            ephemeral=True,
        )

    @discord.ui.button(
        label="Cargo após aprovação",
        style=discord.ButtonStyle.secondary,
        row=2,
    )
    async def configure_approval_role(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message(
                "Este botão só pode ser usado em um servidor.",
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            "Selecione o cargo que será atribuído automaticamente aos candidatos aprovados:",
            view=RecruitmentApprovalRoleSelectView(interaction.guild.id),
            ephemeral=True,
        )


class RecruitmentApplicationView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Recrutar-se",
        style=discord.ButtonStyle.primary,
        emoji="📝",
        custom_id="recrutamento:iniciar",
    )
    async def apply(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message(
                "Os recrutamentos só podem ser enviados em um servidor.",
                ephemeral=True,
            )
            return
        config = get_guild_config(interaction.guild.id)
        if not config["questions"] or not config["results_channel_id"]:
            await interaction.response.send_message(
                "Este recrutamento está temporariamente indisponível. Avise a equipe do servidor.",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(
            RecruitmentQuestionsModal(
                interaction.guild.id,
                interaction.user.id,
                list(config["questions"]),
                0,
                [],
            )
        )


class RecruitmentApprovalView(discord.ui.View):
    def __init__(self, guild_id: int, applicant_id: int):
        super().__init__(timeout=None)
        self.guild_id = guild_id
        self.applicant_id = applicant_id

    @discord.ui.button(
        label="Aprovar Recrutamento",
        style=discord.ButtonStyle.success,
        emoji="✅",
        custom_id="recrutamento:aprovar",
    )
    async def approve(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        guild = interaction.guild
        message = interaction.message
        if guild is None or guild.id != self.guild_id or message is None:
            await interaction.response.send_message(
                "Não foi possível identificar este recrutamento.",
                ephemeral=True,
            )
            return

        application = DATA["applications"].get(str(message.id))
        if (
            not isinstance(application, dict)
            or application.get("applicant_id") != self.applicant_id
        ):
            await interaction.response.send_message(
                "Este recrutamento não está mais disponível para aprovação.",
                ephemeral=True,
            )
            return
        if application.get("approved"):
            await interaction.response.send_message(
                "Este recrutamento já foi aprovado.",
                ephemeral=True,
            )
            return

        config = get_guild_config(guild.id)
        recruiter_role_id = config["notification_role_id"]
        if recruiter_role_id is None:
            await interaction.response.send_message(
                "A equipe ainda não configurou o cargo autorizado a aprovar recrutamentos.",
                ephemeral=True,
            )
            return
        if not isinstance(interaction.user, discord.Member) or not any(
            role.id == recruiter_role_id for role in interaction.user.roles
        ):
            await interaction.response.send_message(
                "Apenas membros do cargo de recrutadores configurado podem aprovar.",
                ephemeral=True,
            )
            return

        approval_role = (
            guild.get_role(config["approval_role_id"])
            if config["approval_role_id"]
            else None
        )
        if approval_role is None:
            await interaction.response.send_message(
                "Configure primeiro o cargo que será atribuído aos aprovados no comando /recrutamento.",
                ephemeral=True,
            )
            return
        if not approval_role.is_assignable():
            await interaction.response.send_message(
                "Não posso atribuir esse cargo. Verifique a hierarquia de cargos do bot e configure outro.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        applicant = guild.get_member(self.applicant_id)
        if applicant is None:
            try:
                applicant = await guild.fetch_member(self.applicant_id)
            except discord.NotFound:
                await interaction.followup.send(
                    "O candidato não está mais neste servidor. Nenhum cargo foi atribuído.",
                    ephemeral=True,
                )
                return
            except discord.HTTPException:
                LOGGER.exception(
                    "Falha ao localizar o candidato %s no servidor %s.",
                    self.applicant_id,
                    self.guild_id,
                )
                await interaction.followup.send(
                    "Não consegui localizar o candidato. Tente novamente.",
                    ephemeral=True,
                )
                return

        try:
            await applicant.add_roles(
                approval_role,
                reason=f"Recrutamento aprovado por {interaction.user}",
            )
        except discord.Forbidden:
            await interaction.followup.send(
                "Não posso atribuir o cargo configurado. Verifique as permissões e a hierarquia de cargos do bot.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            LOGGER.exception(
                "Falha ao atribuir o cargo %s ao candidato %s.",
                approval_role.id,
                self.applicant_id,
            )
            await interaction.followup.send(
                "O Discord não conseguiu atribuir o cargo. Tente novamente.",
                ephemeral=True,
            )
            return

        application["approved"] = True
        application["approved_by"] = interaction.user.id
        application["approval_role_id"] = approval_role.id
        save_data()

        dm_sent = True
        try:
            await applicant.send(
                "Seu recrutamento foi aprovado! Para seguir com o processo, entre em contato com algum recrutador da equipe."
            )
        except discord.Forbidden:
            dm_sent = False
        except discord.HTTPException:
            LOGGER.exception(
                "Falha ao enviar DM de aprovação para o candidato %s.",
                self.applicant_id,
            )
            dm_sent = False
        application["dm_sent"] = dm_sent
        save_data()

        for item in self.children:
            item.disabled = True
        try:
            await message.edit(view=self)
        except discord.HTTPException:
            LOGGER.exception(
                "Não foi possível desativar o botão do recrutamento %s.",
                message.id,
            )

        if dm_sent:
            await interaction.followup.send(
                f"Recrutamento aprovado; {approval_role.mention} foi atribuído e a DM foi enviada.",
                ephemeral=True,
            )
        else:
            await interaction.followup.send(
                f"Recrutamento aprovado e {approval_role.mention} foi atribuído, mas não consegui enviar a DM. O candidato pode ter mensagens diretas bloqueadas.",
                ephemeral=True,
            )

    async def on_error(
        self,
        interaction: discord.Interaction,
        error: Exception,
        item: discord.ui.Item,
    ) -> None:
        await report_recruitment_error(
            interaction,
            error,
            "ao aprovar o recrutamento",
        )


async def report_recruitment_error(
    interaction: discord.Interaction,
    error: Exception,
    context: str,
) -> None:
    LOGGER.error(
        "Falha %s no recrutamento (servidor %s, interação %s).",
        context,
        interaction.guild_id,
        interaction.id,
        exc_info=(type(error), error, error.__traceback__),
    )
    try:
        message = "Não foi possível continuar o recrutamento. Tente novamente ou avise a equipe."
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)
    except discord.HTTPException:
        LOGGER.exception(
            "Não foi possível responder à interação de recrutamento %s.",
            interaction.id,
        )


class ContinueRecruitmentView(discord.ui.View):
    def __init__(
        self,
        guild_id: int,
        applicant_id: int,
        questions: list[str],
        start_index: int,
        answers: list[tuple[str, str]],
    ):
        super().__init__(timeout=900)
        self.guild_id = guild_id
        self.applicant_id = applicant_id
        self.questions = questions
        self.start_index = start_index
        self.answers = answers

    @discord.ui.button(
        label="Continuar",
        style=discord.ButtonStyle.primary,
        emoji="➡️",
    )
    async def continue_recruitment(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        if interaction.user.id != self.applicant_id:
            await interaction.response.send_message(
                "Este recrutamento pertence a outra pessoa.",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(
            RecruitmentQuestionsModal(
                self.guild_id,
                self.applicant_id,
                self.questions,
                self.start_index,
                self.answers,
            )
        )

    async def on_error(
        self,
        interaction: discord.Interaction,
        error: Exception,
        item: discord.ui.Item,
    ) -> None:
        await report_recruitment_error(
            interaction,
            error,
            "ao abrir a próxima etapa",
        )


class RecruitmentQuestionsModal(discord.ui.Modal):
    def __init__(
        self,
        guild_id: int,
        applicant_id: int,
        questions: list[str],
        start_index: int,
        answers: list[tuple[str, str]],
    ):
        end_index = min(start_index + 5, len(questions))
        super().__init__(title=f"Perguntas {start_index + 1}-{end_index}"[:45])
        self.guild_id = guild_id
        self.applicant_id = applicant_id
        self.questions = questions
        self.start_index = start_index
        self.answers = answers
        for index in range(start_index, end_index):
            question = questions[index]
            self.add_item(
                discord.ui.TextInput(
                    label=f"{index + 1}. {question}"[:45],
                    placeholder=question[:100],
                    style=discord.TextStyle.paragraph,
                    max_length=4000,
                    custom_id=f"answer_{index}",
                )
            )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.applicant_id:
            await interaction.response.send_message(
                "Este recrutamento pertence a outra pessoa.",
                ephemeral=True,
            )
            return
        page_answers = [
            str(item.value).strip()
            for item in self.children
            if isinstance(item, discord.ui.TextInput)
        ]
        if any(not answer for answer in page_answers):
            await interaction.response.send_message(
                "Responda a todas as perguntas antes de continuar.",
                ephemeral=True,
            )
            return
        self.answers.extend(
            (self.questions[index], answer)
            for index, answer in zip(
                range(self.start_index, self.start_index + len(page_answers)),
                page_answers,
            )
        )

        next_index = self.start_index + len(page_answers)
        if next_index < len(self.questions):
            await interaction.response.send_message(
                "Etapa salva. Clique abaixo para responder às próximas perguntas.",
                view=ContinueRecruitmentView(
                    self.guild_id,
                    self.applicant_id,
                    self.questions,
                    next_index,
                    self.answers,
                ),
                ephemeral=True,
            )
            return

        await interaction.response.send_message(
            "Você respondeu todas as perguntas. Agora informe seu nick no Roblox:",
            view=RobloxNickView(
                self.guild_id,
                self.applicant_id,
                self.answers,
            ),
            ephemeral=True,
        )

    async def on_error(
        self,
        interaction: discord.Interaction,
        error: Exception,
    ) -> None:
        await report_recruitment_error(
            interaction,
            error,
            "ao processar as respostas",
        )


class RobloxNickView(discord.ui.View):
    def __init__(
        self,
        guild_id: int,
        applicant_id: int,
        answers: list[tuple[str, str]],
    ):
        super().__init__(timeout=900)
        self.guild_id = guild_id
        self.applicant_id = applicant_id
        self.answers = answers

    @discord.ui.button(
        label="Informar nick Roblox",
        style=discord.ButtonStyle.primary,
        emoji="🎮",
    )
    async def enter_nick(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        if interaction.user.id != self.applicant_id:
            await interaction.response.send_message(
                "Este recrutamento pertence a outra pessoa.",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(
            RobloxNickModal(
                self.guild_id,
                self.applicant_id,
                self.answers,
            )
        )

    async def on_error(
        self,
        interaction: discord.Interaction,
        error: Exception,
        item: discord.ui.Item,
    ) -> None:
        await report_recruitment_error(
            interaction,
            error,
            "ao solicitar o nick do Roblox",
        )


class RobloxNickModal(discord.ui.Modal, title="Nick no Roblox"):
    nick_input = discord.ui.TextInput(
        label="Qual é o seu nick no Roblox?",
        placeholder="Digite seu nome de usuário no Roblox",
        max_length=100,
    )

    def __init__(
        self,
        guild_id: int,
        applicant_id: int,
        answers: list[tuple[str, str]],
    ):
        super().__init__()
        self.guild_id = guild_id
        self.applicant_id = applicant_id
        self.answers = answers

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.applicant_id:
            await interaction.response.send_message(
                "Este recrutamento pertence a outra pessoa.",
                ephemeral=True,
            )
            return
        roblox_nick = str(self.nick_input.value).strip()
        if not roblox_nick:
            await interaction.response.send_message(
                "O nick do Roblox não pode ficar vazio.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        if guild is None or guild.id != self.guild_id:
            await interaction.followup.send(
                "Não foi possível identificar o servidor do recrutamento.",
                ephemeral=True,
            )
            return

        config = get_guild_config(self.guild_id)
        channel = (
            guild.get_channel(config["results_channel_id"])
            if config["results_channel_id"]
            else None
        )
        if not isinstance(channel, discord.TextChannel):
            await interaction.followup.send(
                "O canal de recrutamentos não está disponível. Avise a equipe do servidor.",
                ephemeral=True,
            )
            return

        role = (
            guild.get_role(config["notification_role_id"])
            if config["notification_role_id"]
            else None
        )
        content = role.mention if role else None
        allowed_mentions = discord.AllowedMentions(
            roles=[role] if role else [],
            users=False,
            everyone=False,
        )
        try:
            embeds = build_recruitment_embeds(
                interaction.user,
                self.answers,
                roblox_nick,
                config["color"],
            )
            approval_view = RecruitmentApprovalView(guild.id, self.applicant_id)
            approval_message = None
            for index, embed in enumerate(embeds):
                approval_message = await channel.send(
                    content=content if index == 0 else None,
                    embed=embed,
                    view=approval_view if index == len(embeds) - 1 else None,
                    allowed_mentions=allowed_mentions,
                )
        except discord.Forbidden:
            await interaction.followup.send(
                "Não foi possível enviar seu recrutamento. Verifique as permissões do bot no canal da equipe.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            LOGGER.exception(
                "Falha ao enviar recrutamento do membro %s no servidor %s.",
                self.applicant_id,
                self.guild_id,
            )
            await interaction.followup.send(
                "O Discord não conseguiu registrar seu recrutamento. Avise a equipe e tente novamente mais tarde.",
                ephemeral=True,
            )
            return

        if approval_message is None:
            await interaction.followup.send(
                "O recrutamento foi preenchido, mas não foi possível criar a mensagem para aprovação. Avise a equipe.",
                ephemeral=True,
            )
            return

        DATA["applications"][str(approval_message.id)] = {
            "guild_id": guild.id,
            "applicant_id": self.applicant_id,
            "approved": False,
        }
        save_data()
        if APPROVAL_BOT is not None:
            APPROVAL_BOT.add_view(
                approval_view,
                message_id=approval_message.id,
            )
        else:
            LOGGER.error(
                "O bot não está disponível para registrar o botão de aprovação da mensagem %s.",
                approval_message.id,
            )

        await interaction.followup.send(
            "Seu recrutamento foi enviado para a equipe. Obrigado!",
            ephemeral=True,
        )

    async def on_error(
        self,
        interaction: discord.Interaction,
        error: Exception,
    ) -> None:
        await report_recruitment_error(
            interaction,
            error,
            "ao enviar o recrutamento",
        )


def build_recruitment_embeds(
    applicant: discord.User | discord.Member,
    answers: list[tuple[str, str]],
    roblox_nick: str,
    color: int,
) -> list[discord.Embed]:
    title = f"Recrutamento — {applicant.display_name}"
    description = (
        f"**Candidato:** {applicant} (`{applicant.id}`)\n"
        f"**Nick no Roblox:** {roblox_nick}"
    )
    pages: list[list[tuple[str, str]]] = [[]]
    page_characters = len(title) + len(description)
    for question_number, (question, answer) in enumerate(answers, start=1):
        field_name = f"{question_number}. {question}"[:256]
        for part_number, offset in enumerate(range(0, len(answer), 900), start=1):
            value = answer[offset:offset + 900]
            name = field_name if part_number == 1 else f"{field_name} (continuação)"
            if (
                len(pages[-1]) >= 25
                or page_characters + len(name) + len(value) > 5400
            ):
                pages.append([])
                page_characters = len(title) + len(description)
            pages[-1].append((name, value))
            page_characters += len(name) + len(value)

    embeds = []
    for page_number, fields in enumerate(pages, start=1):
        embed = discord.Embed(
            title=title,
            description=description,
            color=color,
            timestamp=discord.utils.utcnow(),
        )
        for name, value in fields:
            embed.add_field(name=name, value=value, inline=False)
        if len(pages) > 1:
            embed.set_footer(text=f"Parte {page_number}/{len(pages)}")
        embeds.append(embed)
    return embeds


def setup(bot, only_bot_owner):
    global APPROVAL_BOT
    APPROVAL_BOT = bot
    bot.add_view(RecruitmentApplicationView())
    for message_id, application in DATA["applications"].items():
        if not isinstance(application, dict) or application.get("approved"):
            continue
        try:
            guild_id = int(application["guild_id"])
            applicant_id = int(application["applicant_id"])
            persistent_message_id = int(message_id)
        except (KeyError, TypeError, ValueError):
            LOGGER.error(
                "Ignorando registro de aprovação inválido para mensagem %s.",
                message_id,
            )
            continue
        bot.add_view(
            RecruitmentApprovalView(guild_id, applicant_id),
            message_id=persistent_message_id,
        )

    @bot.tree.command(
        name="recrutamento",
        description="Configura e publica o painel de recrutamento",
    )
    @app_commands.check(only_bot_owner)
    async def recrutamento(interaction: discord.Interaction) -> None:
        await show_config(interaction)

    return recrutamento
