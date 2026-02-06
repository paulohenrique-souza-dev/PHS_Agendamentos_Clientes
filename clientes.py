from flask import render_template, request, redirect, url_for, flash, abort
from flask_login import login_required, current_user
from datetime import datetime, date, timedelta, time


def register_client_routes(app, mysql, enviar_email, hora_para_hhmm, get_admin_ativo,
                           _to_time, _gerar_slots, _intervalo_livre, _tem_conflito_intervalo):

    # CONFIG DA AGENDA

    DIAS = 7
    BUFFER_MIN = 5

    PADRAO_INICIO = time(8, 0)
    PADRAO_FIM = time(19, 0)

    SLOT_PADRAO = 50
    ENCAIXE_STEP = 10


    #Funçoes Horarios agendamentos
    def _time_to_min(t: time) -> int:
        return t.hour * 60 + t.minute

    def _min_to_time(m: int) -> time:
        return time(m // 60, m % 60)

    def _ceil_time_to_step(t: time, step: int) -> time:
        total = _time_to_min(t)
        total = ((total + step - 1) // step) * step
        return _min_to_time(total)

    def _gera_slots_padrao(inicio: time, fim: time, step: int):
        slots = []
        cur = datetime.combine(date.today(), inicio)
        end = datetime.combine(date.today(), fim)
        while cur <= end:
            slots.append(cur.time())
            cur += timedelta(minutes=step)
        return slots

    def _proximo_slot_padrao_apos(fim_real: time, inicio_grade: time, step: int):
        ini = _time_to_min(inicio_grade)
        cur = _time_to_min(fim_real)
        if cur <= ini:
            return inicio_grade
        k = ((cur - ini + step - 1) // step)
        return _min_to_time(ini + k * step)

    def _intervalos_livres_do_dia(dia, inicio, fim, pausa_ini, pausa_fim, ocupados):
        livres = [(datetime.combine(dia, inicio), datetime.combine(dia, fim))]

        if pausa_ini and pausa_fim:
            pi = datetime.combine(dia, pausa_ini)
            pf = datetime.combine(dia, pausa_fim)
            livres = [(a, b) for a, b in livres if not (a < pf and pi < b)]

        for oi, of in sorted(ocupados):
            novos = []
            for a, b in livres:
                if of <= a or oi >= b:
                    novos.append((a, b))
                else:
                    if a < oi:
                        novos.append((a, oi))
                    if of < b:
                        novos.append((of, b))
            livres = novos

        return livres

    def _gera_disponiveis_com_encaixes(
        dia, inicio, fim, pausa_inicio, pausa_fim,
        ocupados_intervalos, duracao_min, agora,
        buffer_min, bloqueios_set
    ):
        duracao_min = int(duracao_min)

        
        livres = _intervalos_livres_do_dia(
            dia, inicio, fim, pausa_inicio, pausa_fim,
            [(a, b) for a, b in ocupados_intervalos if a.date() == dia]
        )

        disponiveis = set()

        def passa_buffer(dt):
            return dia != agora.date() or dt > agora + timedelta(minutes=buffer_min)

        def cabe(dt):
            
            return any(dt >= a and dt + timedelta(minutes=duracao_min) <= b for a, b in livres)


        # SLOTS PADRÃO

        for sp in _gera_slots_padrao(inicio, fim, SLOT_PADRAO):
            if (dia, sp) in bloqueios_set:
                continue
            dt = datetime.combine(dia, sp)
            if not passa_buffer(dt):
                continue
            if cabe(dt):
                disponiveis.add(sp)



        if duracao_min < SLOT_PADRAO:
            # percorre os intervalos / gera horários a cada 10 min
            for a, b in livres:

                cursor_t = _ceil_time_to_step(a.time(), ENCAIXE_STEP)
                cursor = datetime.combine(dia, cursor_t)


                if cursor < a:
                    cursor += timedelta(minutes=ENCAIXE_STEP)

                # último início
                ultimo_inicio = b - timedelta(minutes=duracao_min)

                while cursor <= ultimo_inicio:
                    t = cursor.time()
                    if (dia, t) not in bloqueios_set:
                        if passa_buffer(cursor) and cabe(cursor):
                            disponiveis.add(t)
                    cursor += timedelta(minutes=ENCAIXE_STEP)


        

        if duracao_min < SLOT_PADRAO:
            for ini, fim_real in ocupados_intervalos:
                if ini.date() != dia:
                    continue

                prox = _proximo_slot_padrao_apos(fim_real.time(), inicio, SLOT_PADRAO)
                if not prox:
                    continue

                cursor = _ceil_time_to_step(fim_real.time(), ENCAIXE_STEP)
                while cursor < prox:
                    dt = datetime.combine(dia, cursor)
                    if (dia, cursor) not in bloqueios_set:
                        if passa_buffer(dt) and cabe(dt):
                            disponiveis.add(cursor)
                    cursor = _min_to_time(_time_to_min(cursor) + ENCAIXE_STEP)

        return sorted(disponiveis)





    # DASH cliente

    @app.route('/dashboard')
    @login_required
    def dashboard():
        if current_user.is_admin:
            return redirect(url_for('admin_dashboard'))

        ver_guardados = request.args.get("guardados") == "1"
        cur = mysql.connection.cursor()

        if ver_guardados:
            cur.execute("""
                SELECT a.id, a.data, a.hora, a.descricao, a.status, b.nome AS barbeiro_nome
                FROM agendamentos a
                JOIN usuarios b ON b.id = a.barbeiro_id
                WHERE a.usuario_id=%s AND a.excluido_usuario=0 AND a.guardado_usuario=1
                ORDER BY a.data DESC, a.hora DESC
            """, (current_user.id,))
        else:
            cur.execute("""
                SELECT a.id, a.data, a.hora, a.descricao, a.status, b.nome AS barbeiro_nome
                FROM agendamentos a
                JOIN usuarios b ON b.id = a.barbeiro_id
                WHERE a.usuario_id=%s AND a.excluido_usuario=0 AND a.guardado_usuario=0
                ORDER BY a.data DESC, a.hora DESC
            """, (current_user.id,))

        agendamentos = cur.fetchall() or []
        cur.close()

        for a in agendamentos:
            a['hora_formatada'] = hora_para_hhmm(a.get('hora'))

        return render_template("dashboard_cliente.html", agendamentos=agendamentos, ver_guardados=ver_guardados)


    # AÇÕES CLIENTE

    @app.route('/cliente/guardar/<int:id>', methods=['POST'])
    @login_required
    def cliente_guardar_agendamento(id):
        if current_user.is_admin:
            abort(403)

        cur = mysql.connection.cursor()
        cur.execute("""UPDATE agendamentos SET guardado_usuario=1 WHERE id=%s AND usuario_id=%s""",
                    (id, current_user.id))
        mysql.connection.commit()
        cur.close()
        flash("Agendamento guardado.", "success")
        return redirect(url_for('dashboard'))

    @app.route('/cliente/restaurar/<int:id>', methods=['POST'])
    @login_required
    def cliente_restaurar_agendamento(id):
        if current_user.is_admin:
            abort(403)

        cur = mysql.connection.cursor()
        cur.execute("""UPDATE agendamentos SET guardado_usuario=0 WHERE id=%s AND usuario_id=%s""",
                    (id, current_user.id))
        mysql.connection.commit()
        cur.close()
        flash("Tudo certo! Seu agendamento retornou a tela inicial.", "success")
        return redirect(url_for('dashboard', guardados=1))

    @app.route('/cliente/excluir/<int:id>', methods=['POST'])
    @login_required
    def cliente_excluir_agendamento(id):
        if current_user.is_admin:
            abort(403)

        cur = mysql.connection.cursor()
        cur.execute("""UPDATE agendamentos SET excluido_usuario=1 WHERE id=%s AND usuario_id=%s""",
                    (id, current_user.id))
        mysql.connection.commit()
        cur.close()
        flash("Agendamento removido da sua lista.", "success")
        return redirect(url_for('dashboard'))

    @app.route("/agendamentos/<int:aid>/cancelar", methods=["POST"], endpoint="cliente_cancelar_agendamento")
    @login_required
    def cliente_cancelar_agendamento(aid):
        cur = mysql.connection.cursor()
        cur.execute("SELECT id, usuario_id FROM agendamentos WHERE id=%s LIMIT 1", (aid,))
        row = cur.fetchone()
        if not row or int(row.get("usuario_id") or 0) != int(current_user.id):
            cur.close()
            abort(403)

        try:
            cur.execute("UPDATE agendamentos SET excluido_usuario=1 WHERE id=%s", (aid,))
            mysql.connection.commit()
            flash("Agendamento cancelado (o horário NÃO será liberado).", "success")
        except Exception as e:
            mysql.connection.rollback()
            print("Erro cancelar cliente:", e)
            flash("Não foi possível cancelar.", "danger")

        cur.close()
        return redirect(url_for("dashboard"))


    # ESCOLHER BARBEIRO

    @app.route('/agendar')
    @login_required
    def escolher_barbeiro():
        cur = mysql.connection.cursor()
        cur.execute("SELECT id, nome FROM usuarios WHERE is_admin=1")
        barbeiros = cur.fetchall() or []
        cur.close()
        return render_template('escolher_barbeiro.html', barbeiros=barbeiros)


    # AGENDAR





    @app.route("/agendar/<int:barbeiro_id>", methods=["GET", "POST"], endpoint="agendar")
    @login_required
    def agendar(barbeiro_id):
        cur = mysql.connection.cursor()


        # BARBEIRO

        cur.execute(
            "SELECT id, nome FROM usuarios WHERE id=%s AND is_admin=1 LIMIT 1",
            (barbeiro_id,)
        )
        barbeiro = cur.fetchone()
        if not barbeiro:
            cur.close()
            abort(404)

        barbeiro_nome = barbeiro.get("nome") or "Barbeiro"

        from zoneinfo import ZoneInfo
        TZ = ZoneInfo("America/Sao_Paulo")

        # sempre usar a MESM
        agora = datetime.now(TZ).replace(tzinfo=None)

        hoje = agora.date()
        data_fim = hoje + timedelta(days=DIAS - 1)

        #
        # SERVIÇOS + BARBEIRO

        cur.execute("""
            SELECT id, nome, duracao_min, preco, barbeiro_id
            FROM barbeiro_servicos
            WHERE ativo=1 AND barbeiro_id IN (0, %s)
            ORDER BY barbeiro_id DESC, nome
        """, (barbeiro_id,))
        servicos_disponiveis = cur.fetchall() or []

        servicos_get_ids = request.args.getlist("servicos", type=int) or []

        duracao_total_get = SLOT_PADRAO
        valor_total_get = 0.0
        descricao_get = ""

        if servicos_get_ids:
            placeholders = ",".join(["%s"] * len(servicos_get_ids))
            cur.execute(
                f"""
                SELECT id, nome, duracao_min, preco
                FROM barbeiro_servicos
                WHERE ativo=1 AND barbeiro_id IN (0, %s)
                  AND id IN ({placeholders})
                """,
                (barbeiro_id, *servicos_get_ids),
            )
            rows = cur.fetchall() or []
            if len(rows) == len(servicos_get_ids):
                duracao_total_get = sum(int(r["duracao_min"]) for r in rows) or SLOT_PADRAO
                valor_total_get = sum(float(r["preco"]) for r in rows)
                # preserva ordem do retorno (se quiser manter exatamente como vinha)
                descricao_get = " + ".join(r["nome"] for r in rows)


        # OCUPADOS

        ini_periodo = datetime.combine(hoje, time.min)
        fim_periodo = datetime.combine(data_fim + timedelta(days=1), time.min)

        cur.execute("""
            SELECT inicio, fim
            FROM agendamentos
            WHERE barbeiro_id=%s
              AND inicio >= %s AND inicio < %s
              AND status <> 'recusado'
              AND excluido_admin=0
              AND liberado_superadmin=0
        """, (barbeiro_id, ini_periodo, fim_periodo))

        ocupados_intervalos = [(r["inicio"], r["fim"]) for r in (cur.fetchall() or [])]


        # CONFIG POR DIA

        cur.execute("""
            SELECT data, fechado, inicio, fim, pausa_inicio, pausa_fim
            FROM barbeiro_horarios
            WHERE barbeiro_id=%s AND data BETWEEN %s AND %s
        """, (barbeiro_id, hoje, data_fim))

        cfg_por_dia = {
            r["data"]: {
                "fechado": bool(r["fechado"]),
                "inicio": _to_time(r["inicio"]),
                "fim": _to_time(r["fim"]),
                "pausa_inicio": _to_time(r["pausa_inicio"]),
                "pausa_fim": _to_time(r["pausa_fim"]),
            }
            for r in (cur.fetchall() or [])
        }


        # BLOQ

        cur.execute("""
            SELECT data, hora
            FROM barbeiro_bloqueios
            WHERE barbeiro_id=%s AND data BETWEEN %s AND %s
        """, (barbeiro_id, hoje, data_fim))

        bloqueios = {(r["data"], _to_time(r["hora"])) for r in (cur.fetchall() or [])}

        # AGENDA (GET)
        agenda = []

        for i in range(DIAS):
            dia = hoje + timedelta(days=i)
            cfg = cfg_por_dia.get(dia)

            if cfg and cfg["fechado"]:
                agenda.append({"data": dia, "horarios": []})
                continue

            inicio = cfg["inicio"] if cfg and cfg["inicio"] else PADRAO_INICIO
            fim = cfg["fim"] if cfg and cfg["fim"] else PADRAO_FIM

            slots = _gera_disponiveis_com_encaixes(
                dia=dia,
                inicio=inicio,
                fim=fim,
                pausa_inicio=cfg.get("pausa_inicio") if cfg else None,
                pausa_fim=cfg.get("pausa_fim") if cfg else None,
                ocupados_intervalos=ocupados_intervalos,
                duracao_min=duracao_total_get,
                agora=agora,  # ✅usa o mesmo "agora" do top
                buffer_min=BUFFER_MIN,
                bloqueios_set=bloqueios
            )

            agenda.append({"data": dia, "horarios": slots})


        # POST — CONFIRMAÇÃO

        if request.method == "POST":
            data_form = request.form.get("data")
            hora_form = request.form.get("hora")
            servicos_ids = request.form.getlist("servicos", type=int)

            if not data_form or not hora_form or not servicos_ids:
                flash("Selecione serviços, data e horário.", "danger")
                cur.close()
                return redirect(url_for("agendar", barbeiro_id=barbeiro_id))

            # faz datetime
            y, m, d = map(int, data_form.split("-"))
            hh, mm = map(int, hora_form.split(":"))
            dt_inicio = datetime(y, m, d, hh, mm).replace(second=0, microsecond=0)
            dia_escolhido = dt_inicio.date()

            # pega configs do dia escolhido de get
            cfg_post = cfg_por_dia.get(dia_escolhido)

            if cfg_post and cfg_post["fechado"]:
                flash("Este dia está fechado.", "danger")
                cur.close()
                return redirect(url_for("agendar", barbeiro_id=barbeiro_id))

            inicio_post = cfg_post["inicio"] if cfg_post and cfg_post["inicio"] else PADRAO_INICIO
            fim_post = cfg_post["fim"] if cfg_post and cfg_post["fim"] else PADRAO_FIM
            pausa_ini_post = cfg_post.get("pausa_inicio") if cfg_post else None
            pausa_fim_post = cfg_post.get("pausa_fim") if cfg_post else None


            placeholders = ",".join(["%s"] * len(servicos_ids))
            cur.execute(
                f"""
                SELECT id, nome, duracao_min, preco
                FROM barbeiro_servicos
                WHERE ativo=1 AND barbeiro_id IN (0, %s)
                  AND id IN ({placeholders})
                """,
                (barbeiro_id, *servicos_ids),
            )

            escolhidos = cur.fetchall() or []

            # valida se veio
            if len(escolhidos) != len(servicos_ids):
                flash("Serviço inválido. Selecione novamente.", "danger")
                cur.close()
                return redirect(url_for("agendar", barbeiro_id=barbeiro_id))

            duracao_total = sum(int(s["duracao_min"]) for s in escolhidos) or 0
            valor_total = sum(float(s["preco"]) for s in escolhidos) or 0.0
            descricao = " + ".join(s["nome"] for s in escolhidos)

            if duracao_total <= 0:
                flash("Duração inválida.", "danger")
                cur.close()
                return redirect(url_for("agendar", barbeiro_id=barbeiro_id))


            agora_post = datetime.now(TZ).replace(tzinfo=None)

            slots_validos = _gera_disponiveis_com_encaixes(
                dia=dia_escolhido,
                inicio=inicio_post,
                fim=fim_post,
                pausa_inicio=pausa_ini_post,
                pausa_fim=pausa_fim_post,
                ocupados_intervalos=ocupados_intervalos,
                duracao_min=duracao_total,
                agora=agora_post,
                buffer_min=BUFFER_MIN,
                bloqueios_set=bloqueios
            )

            if dt_inicio.time() not in slots_validos:
                flash("Horário indisponível.", "danger")
                cur.close()
                return redirect(url_for("agendar", barbeiro_id=barbeiro_id))

            dt_fim = dt_inicio + timedelta(minutes=duracao_total)

            cur.execute("""
                INSERT INTO agendamentos
                (usuario_id, barbeiro_id, data, hora, descricao, confirmado, status, valor,
                 inicio, fim, liberado_superadmin,
                 excluido_admin, excluido_usuario, oculto, oculto_usuario, guardado_usuario)
                VALUES (%s,%s,%s,%s,%s,1,'confirmado',%s,%s,%s,0,0,0,0,0,0)
            """, (
                current_user.id, barbeiro_id,
                data_form, hora_form, descricao,
                valor_total, dt_inicio, dt_fim
            ))

            mysql.connection.commit()

            # Email smtp
            try:
                dia_br = dt_inicio.strftime("%d/%m/%Y")
                hora_inicio_br = dt_inicio.strftime("%H:%M")
                hora_fim_br = dt_fim.strftime("%H:%M")

                assunto = "Agendamento confirmado • Barbearia "

                html = f"""
    <div style="margin:0;padding:0;background:#f3f4f6;">
      <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#f3f4f6;padding:24px 0;">
        <tr>
          <td align="center">
            <table role="presentation" width="560" cellspacing="0" cellpadding="0" style="width:560px;max-width:560px;background:#ffffff;border-radius:18px;overflow:hidden;box-shadow:0 10px 30px rgba(0,0,0,.08);border:1px solid #e5e7eb;">

              <tr>
                <td style="background:linear-gradient(135deg,#3b82f6,#1e3a8a);padding:22px 22px;">
                  <div style="font-family:Arial,sans-serif;color:#ffffff">
                    <div style="font-size:14px;opacity:.95;font-weight:900;letter-spacing:.2px;color:#ffffff;">
                      Barbearia
                    </div>
                    <div style="margin-top:6px;font-size:22px;font-weight:900;line-height:1.2;color:#ffffff;">
                      Agendamento confirmado ✅
                    </div>
                    <div style="margin-top:6px;font-size:13px;opacity:.95;color:#ffffff;">
                      Seu horário foi reservado com sucesso.
                    </div>
                  </div>
                </td>
              </tr>

              <tr>
                <td style="padding:22px 22px 6px 22px;">
                  <div style="font-family:Arial,sans-serif;color:#111827;">
                    <p style="margin:0 0 12px 0;font-size:15px;line-height:1.6;">
                      Olá, <b>{current_user.nome}</b>! 👋<br>
                      Abaixo estão os detalhes do seu agendamento:
                    </p>

                    <div style="border:1px solid #e5e7eb;border-radius:14px;padding:14px 14px;background:#f9fafb;">
                      <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="font-family:Arial,sans-serif;">
                        <tr>
                          <td style="padding:8px 0;color:#6b7280;font-size:12px;font-weight:800;text-transform:uppercase;letter-spacing:.5px;">
                            Barbeiro
                          </td>
                          <td align="right" style="padding:8px 0;color:#111827;font-size:14px;font-weight:800;">
                            {barbeiro_nome}
                          </td>
                        </tr>
                        <tr>
                          <td style="padding:8px 0;color:#6b7280;font-size:12px;font-weight:800;text-transform:uppercase;letter-spacing:.5px;">
                            Serviço(s)
                          </td>
                          <td align="right" style="padding:8px 0;color:#111827;font-size:14px;font-weight:800;">
                            {descricao}
                          </td>
                        </tr>
                        <tr>
                          <td style="padding:8px 0;color:#6b7280;font-size:12px;font-weight:800;text-transform:uppercase;letter-spacing:.5px;">
                            Dia
                          </td>
                          <td align="right" style="padding:8px 0;color:#111827;font-size:14px;font-weight:800;">
                            {dia_br}
                          </td>
                        </tr>
                        <tr>
                          <td style="padding:8px 0;color:#6b7280;font-size:12px;font-weight:800;text-transform:uppercase;letter-spacing:.5px;">
                            Início
                          </td>
                          <td align="right" style="padding:8px 0;color:#111827;font-size:14px;font-weight:900;">
                            {hora_inicio_br}
                          </td>
                        </tr>
                        <tr>
                          <td style="padding:8px 0;color:#6b7280;font-size:12px;font-weight:800;text-transform:uppercase;letter-spacing:.5px;">
                            Fim
                          </td>
                          <td align="right" style="padding:8px 0;color:#111827;font-size:14px;font-weight:900;">
                            {hora_fim_br}
                          </td>
                        </tr>
                        <tr>
                          <td style="padding:8px 0;color:#6b7280;font-size:12px;font-weight:800;text-transform:uppercase;letter-spacing:.5px;">
                            Duração
                          </td>
                          <td align="right" style="padding:8px 0;color:#111827;font-size:14px;font-weight:900;">
                            {duracao_total} min
                          </td>
                        </tr>
                        <tr>
                          <td style="padding:8px 0;color:#6b7280;font-size:12px;font-weight:800;text-transform:uppercase;letter-spacing:.5px;">
                            Valor
                          </td>
                          <td align="right" style="padding:8px 0;color:#111827;font-size:14px;font-weight:900;">
                            R$ {valor_total:,.2f}
                          </td>
                        </tr>
                      </table>
                    </div>

                    <div style="margin:14px 0 0 0;padding:12px 12px;border-radius:12px;background:#ecfeff;border:1px solid #a5f3fc;">
                      <div style="font-size:13px;color:#0f172a;line-height:1.5;">
                        <b>Observação:</b> Chegue com <b>5 a 10min</b> de antecedência para não atrasar os demais clientes.
                      </div>
                    </div>
                  </div>
                </td>
              </tr>

              <tr>
                <td style="padding:14px 22px 22px 22px;">
                  <div style="font-family:Arial,sans-serif;color:#6b7280;font-size:12px;line-height:1.6;">
                    Se tiver algum problema, entre em contato com a barbearia
                    <a href="#" style="color:#2563eb;text-decoration:none;font-weight:800;">aqui</a>.
                    <br><br>
                    <span style="color:#111827;font-weight:800;">Obrigado pela preferência!</span> ✂️
                  </div>

                  <div style="margin-top:14px;border-top:1px solid #e5e7eb;padding-top:12px;font-family:Arial,sans-serif;color:#9ca3af;font-size:11px;line-height:1.5;">
                    Esta é uma mensagem automática. Por favor, não responda este e-mail.
                  </div>

                  <div style="margin-top:14px;border-top:1px solid #e5e7eb;padding-top:12px;font-family:Arial,sans-serif;color:#9ca3af;font-size:11px;line-height:1.5;">
                    Desenvolvido por
                    <a href="#" target="_blank" style="color:#2563eb;text-decoration:none;font-weight:800;">
                      PHS Systems
                    </a>.
                  </div>
                </td>
              </tr>

            </table>
          </td>
        </tr>
      </table>
    </div>
    """


                enviar_email(current_user.email, assunto, html)

            except Exception as e:
                print("Erro ao enviar email:", e)

            flash("Agendamento confirmado com sucesso!", "success")
            cur.close()
            return redirect(url_for("dashboard"))

        cur.close()
        return render_template(
            "agendar.html",
            agenda=agenda,
            hoje=hoje,
            barbeiro_id=barbeiro_id,
            barbeiro_nome=barbeiro_nome,
            servicos_disponiveis=servicos_disponiveis,
            servicos_sel=servicos_get_ids,
            duracao_total=duracao_total_get,
            valor_total=valor_total_get,
            descricao_sel=descricao_get,
            slot_min=SLOT_PADRAO,
        )


    @app.route("/cliente/horarios-disponiveis", methods=["POST"])
    @login_required
    def cliente_horarios_disponiveis():
        data = request.json

        dia = datetime.strptime(data["data"], "%Y-%m-%d").date()
        barbeiro_id = int(data["barbeiro_id"])
        duracao_min = int(data["duracao_min"])

        cur = mysql.connection.cursor()

        # expediente
        cur.execute("""
            SELECT inicio_expediente, fim_expediente
            FROM barbeiros
            WHERE id = %s
        """, (barbeiro_id,))
        exp = cur.fetchone()
        if not exp:
            return {"horarios": []}

        inicio_exp = _to_time(exp["inicio_expediente"])
        fim_exp = _to_time(exp["fim_expediente"])

        # agendamentos do dia
        cur.execute("""
            SELECT inicio, fim
            FROM agendamentos
            WHERE barbeiro_id = %s
              AND DATE(inicio) = %s
              AND status <> 'recusado'
              AND excluido_admin = 0
              AND excluido_usuario = 0
            ORDER BY inicio
        """, (barbeiro_id, dia))

        ags = cur.fetchall()
        cur.close()


        ocupados = []
        for a in ags:
            ocupados.append((a["inicio"], a["fim"]))

        # montando intervalos livres
        livres = []
        cursor = datetime.combine(dia, inicio_exp)

        fim_expediente = datetime.combine(dia, fim_exp)

        for ini, fim in ocupados:
            if cursor < ini:
                livres.append((cursor, ini))
            cursor = max(cursor, fim)

        if cursor < fim_expediente:
            livres.append((cursor, fim_expediente))


        horarios_validos = []
        for ini, fim in livres:
            if (fim - ini).total_seconds() >= duracao_min * 60:
                horarios_validos.append(ini.strftime("%H:%M"))

        return {"horarios": horarios_validos}


    @app.route("/cliente/agendar", methods=["POST"])
    @login_required
    def cliente_agendar():
        data = request.json

        barbeiro_id = int(data["barbeiro_id"])
        data_str = data["data"]
        hora_str = data["hora"]
        duracao_min = int(data["duracao_min"])
        servico_id = int(data["servico_id"])

        dia = datetime.strptime(data_str, "%Y-%m-%d").date()
        hora = datetime.strptime(hora_str, "%H:%M").time()

        dt_inicio = datetime.combine(dia, hora)
        dt_fim = dt_inicio + timedelta(minutes=duracao_min)

        cur = mysql.connection.cursor()

        # valida conflito clientes
        if _tem_conflito_intervalo(cur, barbeiro_id, dt_inicio, dt_fim):
            cur.close()
            return {"erro": "Horário não disponível"}, 409

        # grava
        cur.execute("""
            INSERT INTO agendamentos
            (usuario_id, barbeiro_id, servico_id, inicio, fim, status)
            VALUES (%s, %s, %s, %s, %s, 'confirmado')
        """, (
            current_user.id,
            barbeiro_id,
            servico_id,
            dt_inicio,
            dt_fim
        ))

        mysql.connection.commit()
        cur.close()

        return {"ok": True}





