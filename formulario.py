"""Sistema de candidaturas configurável para vagas da equipe."""

import json
import logging
import os

import discord
from discord import app_commands


DATA_FILE = "formularios.json"
LOGGER = logging.getLogger(__name__)


def load_data() -> dict:
    if not os.path.exists(DATA_FILE):
        return {"guilds": {}}
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)
    except (json.JSONDecodeError, OSError):
        LOGGER.exception("Não foi possível carregar as configurações dos formulários.")
        return {"guilds": {}}
    if not isinstance(data, dict):
        LOGGER.error("O arquivo de formulários não contém um objeto JSON.")
        return {"guilds": {}}
    data.setdefault("guilds", {})
    return data


def save_data() -> None:
    with open(DATA_FILE, "w", encoding="utf-8") as file:
        json.dump(DATA, file, ensure_ascii=False, indent=2)


DATA = load_data()


def get_guild_config(guild_id: int) -> dict:
    guilds = DATA["guilds"]
    config = guilds.setdefault(
        str(guild_id),
        {
            "title": "Candidatura para a equipe",
            "description": "Responda às perguntas para se candidatar a uma vaga na equipe.",
            "color": 0x5865F2,
            "questions": [],
            "panel_channel_id": None,
            "panel_message_id": None,
            "results_channel_id": None,
        },
    )
    config.setdefault("title", "Candidatura para a equipe")
    config.setdefault(
        "description",
        "Responda às perguntas para se candidatar a uma vaga na equipe.",
    )
    config.setdefault("color", 0x5865F2)
    config.setdefault("questions", [])
    config.setdefault("panel_channel_id", None)
    config.setdefault("panel_message_id", None)
    config.setdefault("results_channel_id", None)
    return config


def config_embed(guild: discord.Guild, config: dict) -> discord.Embed:
    panel_channel = guild.get_channel(config["panel_channel_id"]) if config["panel_channel_id"] else None
    results_channel = guild.get_channel(config["results_channel_id"]) if config["results_channel_id"] else None
    questions = config["questions"]
    preview = "\n".join(
        f"**{index}.** {question[:100]}"
        for index, question in enumerate(questions[:10], start=1)
    ) or "Nenhuma pergunta adicionada."
    if len(questions) > 10:
        preview += f"\n… e mais {len(questions) - 10} pergunta(s)."

    embed = discord.Embed(
        title="⚙️ Configuração do formulário",
        description=(
            "Use os botões para editar a embed, definir os canais e gerenciar as perguntas.\n\n"
            f"**Título publicado:** {config['title']}\n"
            f"**Descrição publicada:** {config['description'][:500]}\n\n"
            f"**Canal do painel:** {panel_channel.mention if panel_channel else 'Não configurado'}\n"
            f"**Canal das candidaturas:** {results_channel.mention if results_channel else 'Não configurado'}\n"
            f"**Perguntas ({len(questions)}):**\n{preview}"
        ),
        color=config["color"],
    )
    embed.set_footer(text="O painel só poderá ser publicado depois de configurar os canais e adicionar perguntas.")
    return embed


def panel_embed(config: dict) -> discord.Embed:
    return discord.Embed(
        title=config["title"],
        description=config["description"],
        color=config["color"],
    )


class FormConfigModal(discord.ui.Modal, title="Editar embed do formulário"):
    title_input = discord.ui.TextInput(
        label="Título",
        max_length=256,
    )
    description_input = discord.ui.TextInput(
        label="Descrição",
        style=discord.TextStyle.paragraph,
        max_length=4000,
    )
    color_input = discord.ui.TextInput(
        label="Cor hexadecimal sem #",
        max_length=6,
    )

    def __init__(self, guild_id: int):
        super().__init__()
        self.guild_id = guild_id
        config = get_guild_config(guild_id)
        self.title_input.default = config["title"]
        self.description_input.default = config["description"]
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
        config["title"] = str(self.title_input.value).strip()
        config["description"] = str(self.description_input.value).strip()
        config["color"] = int(color_text, 16)
        save_data()
        await show_config(interaction)


class ChannelsConfigModal(discord.ui.Modal, title="Configurar canais"):
    panel_channel_id = discord.ui.TextInput(
        label="ID do canal onde publicar o painel",
        placeholder="Deixe vazio para desconfigurar",
        required=False,
        max_length=25,
    )
    results_channel_id = discord.ui.TextInput(
        label="ID do canal para receber candidaturas",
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

    async def on_submit(self, interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message("Este formulário só pode ser configurado em um servidor.", ephemeral=True)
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
                await interaction.response.send_message("Os IDs dos canais devem conter apenas números.", ephemeral=True)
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
        await show_config(interaction)


class AddQuestionModal(discord.ui.Modal, title="Adicionar pergunta"):
    question_input = discord.ui.TextInput(
        label="Pergunta",
        placeholder="Escreva a pergunta que os candidatos deverão responder",
        style=discord.TextStyle.paragraph,
        max_length=200,
    )

    def __init__(self, guild_id: int):
        super().__init__()
        self.guild_id = guild_id

    async def on_submit(self, interaction: discord.Interaction):
        question = str(self.question_input.value).strip()
        if not question:
            await interaction.response.send_message("A pergunta não pode ficar vazia.", ephemeral=True)
            return
        get_guild_config(self.guild_id)["questions"].append(question)
        save_data()
        await show_config(interaction)


class RemoveQuestionModal(discord.ui.Modal, title="Remover pergunta"):
    question_number = discord.ui.TextInput(
        label="Número da pergunta",
        placeholder="Exemplo: 2",
        max_length=10,
    )

    def __init__(self, guild_id: int):
        super().__init__()
        self.guild_id = guild_id

    async def on_submit(self, interaction: discord.Interaction):
        config = get_guild_config(self.guild_id)
        value = str(self.question_number.value).strip()
        if not value.isdecimal() or not 1 <= int(value) <= len(config["questions"]):
            await interaction.response.send_message("Informe o número de uma pergunta existente.", ephemeral=True)
            return
        removed = config["questions"].pop(int(value) - 1)
        save_data()
        await show_config(interaction, notice=f"Pergunta removida: {removed}")


async def show_config(interaction: discord.Interaction, notice: str | None = None):
    if interaction.guild is None:
        await interaction.response.send_message("Este comando só pode ser usado em um servidor.", ephemeral=True)
        return
    config = get_guild_config(interaction.guild.id)
    await interaction.response.send_message(
        content=notice,
        embed=config_embed(interaction.guild, config),
        view=FormConfigView(),
        ephemeral=True,
    )


class FormConfigView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=300)

    @discord.ui.button(label="Editar embed", style=discord.ButtonStyle.primary, emoji="✏️")
    async def edit_embed(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.guild is None:
            await interaction.response.send_message("Este botão só pode ser usado em um servidor.", ephemeral=True)
            return
        await interaction.response.send_modal(FormConfigModal(interaction.guild.id))

    @discord.ui.button(label="Configurar canais", style=discord.ButtonStyle.secondary, emoji="📍")
    async def configure_channels(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.guild is None:
            await interaction.response.send_message("Este botão só pode ser usado em um servidor.", ephemeral=True)
            return
        await interaction.response.send_modal(ChannelsConfigModal(interaction.guild.id))

    @discord.ui.button(label="Adicionar pergunta", style=discord.ButtonStyle.success, emoji="➕")
    async def add_question(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.guild is None:
            await interaction.response.send_message("Este botão só pode ser usado em um servidor.", ephemeral=True)
            return
        await interaction.response.send_modal(AddQuestionModal(interaction.guild.id))

    @discord.ui.button(label="Remover pergunta", style=discord.ButtonStyle.danger, emoji="🗑️")
    async def remove_question(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.guild is None:
            await interaction.response.send_message("Este botão só pode ser usado em um servidor.", ephemeral=True)
            return
        if not get_guild_config(interaction.guild.id)["questions"]:
            await interaction.response.send_message("Ainda não há perguntas para remover.", ephemeral=True)
            return
        await interaction.response.send_modal(RemoveQuestionModal(interaction.guild.id))

    @discord.ui.button(label="Publicar painel", style=discord.ButtonStyle.success, emoji="📨")
    async def publish_panel(self, interaction: discord.Interaction, button: discord.ui.Button):
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message("Este botão só pode ser usado em um servidor.", ephemeral=True)
            return
        config = get_guild_config(guild.id)
        if not config["questions"]:
            await interaction.response.send_message("Adicione pelo menos uma pergunta antes de publicar.", ephemeral=True)
            return
        if not config["panel_channel_id"] or not config["results_channel_id"]:
            await interaction.response.send_message(
                "Configure o canal do painel e o canal que receberá as candidaturas antes de publicar.",
                ephemeral=True,
            )
            return

        channel = guild.get_channel(config["panel_channel_id"])
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message("O canal do painel não está disponível.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        try:
            panel_message = None
            if config["panel_message_id"]:
                try:
                    panel_message = await channel.fetch_message(config["panel_message_id"])
                except discord.NotFound:
                    panel_message = None
            if panel_message is None:
                panel_message = await channel.send(embed=panel_embed(config), view=FormApplicationView())
            else:
                await panel_message.edit(embed=panel_embed(config), view=FormApplicationView())
        except discord.Forbidden:
            await interaction.followup.send(
                "Não tenho permissão para enviar ou editar mensagens no canal do painel.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            LOGGER.exception("Falha ao publicar painel de candidaturas no servidor %s.", guild.id)
            await interaction.followup.send("O Discord não conseguiu publicar o painel. Tente novamente.", ephemeral=True)
            return

        config["panel_message_id"] = panel_message.id
        save_data()
        await interaction.followup.send(f"Painel publicado em {channel.mention}.", ephemeral=True)


class FormApplicationView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Candidatar-se",
        style=discord.ButtonStyle.primary,
        emoji="📝",
        custom_id="formulario:iniciar",
    )
    async def apply(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.guild is None:
            await interaction.response.send_message("As candidaturas só podem ser enviadas em um servidor.", ephemeral=True)
            return
        config = get_guild_config(interaction.guild.id)
        if not config["questions"] or not config["results_channel_id"]:
            await interaction.response.send_message(
                "Este formulário está temporariamente indisponível. Avise a equipe do servidor.",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(
            ApplicationModal(interaction.guild.id, interaction.user.id, list(config["questions"]), 0, [])
        )


async def report_application_error(
    interaction: discord.Interaction,
    error: Exception,
    context: str,
) -> None:
    LOGGER.error(
        "Falha %s na candidatura (servidor %s, interação %s).",
        context,
        interaction.guild_id,
        interaction.id,
        exc_info=(type(error), error, error.__traceback__),
    )
    try:
        message = "Não foi possível continuar o formulário. Tente novamente ou avise a equipe."
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)
    except discord.HTTPException:
        LOGGER.exception(
            "Não foi possível responder à interação do formulário %s.",
            interaction.id,
        )


class ContinueApplicationView(discord.ui.View):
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

    @discord.ui.button(label="Continuar", style=discord.ButtonStyle.primary, emoji="➡️")
    async def continue_application(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.applicant_id:
            await interaction.response.send_message(
                "Este formulário pertence a outra pessoa.",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(
            ApplicationModal(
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
    ):
        await report_application_error(interaction, error, "ao abrir a próxima etapa")


class ApplicationModal(discord.ui.Modal):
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
            label = f"{index + 1}. {question}"[:45]
            self.add_item(
                discord.ui.TextInput(
                    label=label,
                    placeholder=question[:100],
                    style=discord.TextStyle.paragraph,
                    max_length=4000,
                    custom_id=f"answer_{index}",
                )
            )

    async def on_submit(self, interaction: discord.Interaction):
        page_answers = [
            str(item.value).strip()
            for item in self.children
            if isinstance(item, discord.ui.TextInput)
        ]
        if any(not answer for answer in page_answers):
            await interaction.response.send_message("Responda a todas as perguntas antes de continuar.", ephemeral=True)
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
                view=ContinueApplicationView(
                    self.guild_id,
                    self.applicant_id,
                    self.questions,
                    next_index,
                    self.answers,
                ),
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        if guild is None or interaction.user.id != self.applicant_id:
            await interaction.followup.send("Não foi possível identificar o servidor ou candidato.", ephemeral=True)
            return

        config = get_guild_config(self.guild_id)
        channel = guild.get_channel(config["results_channel_id"]) if config["results_channel_id"] else None
        if not isinstance(channel, discord.TextChannel):
            await interaction.followup.send(
                "O canal de candidaturas não está disponível. Avise a equipe do servidor.",
                ephemeral=True,
            )
            return

        try:
            embeds = build_application_embeds(interaction.user, self.answers, config["color"])
            for index, embed in enumerate(embeds):
                await channel.send(
                    content=interaction.user.mention if index == 0 else None,
                    embed=embed,
                )
        except discord.Forbidden:
            await interaction.followup.send(
                "Não foi possível enviar sua candidatura: o bot não tem permissão para escrever no canal da equipe.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            LOGGER.exception(
                "Falha ao enviar candidatura do membro %s no servidor %s.",
                self.applicant_id,
                self.guild_id,
            )
            await interaction.followup.send(
                "O Discord não conseguiu registrar sua candidatura. Avise a equipe e tente novamente mais tarde.",
                ephemeral=True,
            )
            return

        await interaction.followup.send("Sua candidatura foi enviada para a equipe. Obrigado!", ephemeral=True)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        await report_application_error(interaction, error, "ao processar as respostas")


def build_application_embeds(
    applicant: discord.User | discord.Member,
    answers: list[tuple[str, str]],
    color: int,
) -> list[discord.Embed]:
    title = f"Candidatura — {applicant.display_name}"
    description = f"**Candidato:** {applicant.mention}\n**ID:** `{applicant.id}`"
    pages: list[list[tuple[str, str]]] = [[]]
    page_characters = len(title) + len(description)
    for question_number, (question, answer) in enumerate(answers, start=1):
        field_name = f"{question_number}. {question}"
        for part_number, offset in enumerate(range(0, len(answer), 900), start=1):
            value = answer[offset:offset + 900]
            name = field_name if part_number == 1 else f"{field_name} (continuação)"
            if len(pages[-1]) >= 25 or page_characters + len(name) + len(value) > 5400:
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
    bot.add_view(FormApplicationView())

    @bot.tree.command(
        name="formulario",
        description="Configura e publica o formulário de candidaturas para a equipe",
    )
    @app_commands.check(only_bot_owner)
    async def formulario(interaction: discord.Interaction):
        await show_config(interaction)

    return formulario
