"""Fluxo principal: decide qual técnica usar e registra os passos."""
from dataclasses import dataclass, field

import sympy as sp

from app.motor import passos
from app.motor.entrada import x
from app.motor.formas import identificar_forma, lados_definidos, limite_da_parte
from app.motor.laterais import analisar_sinais, calcular_laterais, concluir
from app.motor.passos import Passo
from app.motor.seguro import limite_seguro
from app.motor.tecnicas import (
    aplicar_limites_fundamentais, aplicar_lhopital, denominador_comum,
    dividir_pela_maior_potencia_com_raiz, divisao_maior_potencia, fatorar_e_cancelar,
    intervalo_limitado, limitada_sobre_infinito, mudar_sinal_de_x,
    potencia_para_exponencial, produto_como_quociente, racionalizar,
    racionalizar_oo_menos_oo, separar_raizes, termo_dominante,
)

PROFUNDIDADE_MAXIMA = 5

# Funções descontínuas: a substituição direta não vale para elas.
FUNCOES_DESCONTINUAS = (sp.floor, sp.ceiling, sp.sign)


@dataclass
class Resultado:
    resolvido: bool
    existe: bool | None = None
    valor: sp.Expr | None = None
    passos: list[Passo] = field(default_factory=list)
    validado: bool | None = None  # conferido com sp.limit (None: não conferido)
    esquerda: sp.Expr | None = None  # limite lateral (ponto finito)
    direita: sp.Expr | None = None


def _tem_zero_elevado_a_zero(expressao: sp.Expr, ponto: sp.Expr) -> bool:
    """O SymPy diz 0**0 = 1, mas para limites 0^0 é indeterminação."""
    for potencia in expressao.atoms(sp.Pow):
        base = potencia.base.subs(x, ponto)
        expoente = potencia.exp.subs(x, ponto)
        if base == 0 and expoente == 0:
            return True
    return False


def _pode_sair_dos_reais(expressao: sp.Expr) -> bool:
    """Polinômios, quocientes, sen, cos, e^x... são reais onde existem. Só
    logaritmo, potência de expoente não inteiro e afins podem dar não real."""
    seguras = (sp.sin, sp.cos, sp.tan, sp.exp, sp.Abs, sp.floor, sp.ceiling, sp.sign)
    for parte in sp.preorder_traversal(expressao):
        if parte.is_Pow and not parte.exp.is_Integer and parte.base != sp.E:
            return True
        if parte.is_Function and not isinstance(parte, seguras):
            return True
    return False


def _argumentos_restritos(expressao: sp.Expr) -> list[sp.Expr]:
    """Subexpressões que dependem de x e restringem o domínio real do tipo de
    função que o motor cobre: o argumento de um log (precisa ser > 0) e a
    base de uma potência de expoente racional não inteiro (raiz quadrada,
    cúbica etc.; o SymPy trata base negativa como não real nesses casos,
    mesmo com x real). Qualquer outra operação (exponencial, seno, cosseno,
    polinômio, piso...) já é real em toda a reta, então não entra aqui."""
    argumentos = [log.args[0] for log in expressao.atoms(sp.log) if log.args[0].has(x)]
    for potencia in expressao.atoms(sp.Pow):
        base, expoente = potencia.base, potencia.exp
        if expoente.is_Rational and not expoente.is_Integer and base.has(x):
            argumentos.append(base)
    return argumentos


def _argumento_seguro_no_infinito(argumento: sp.Expr, ponto: sp.Expr) -> bool:
    """O argumento restrito (de um log ou de uma potência fracionária) fica
    garantidamente positivo perto do infinito pedido? Primeiro tenta o
    limite do argumento: se tende a +oo, por definição ele fica eventualmente
    maior que qualquer número (inclusive 0), logo eventualmente positivo; se
    tende a um número finito estritamente positivo, por continuidade ele
    fica positivo perto do infinito. Isso cobre casos como sen(x/7) + 2, cujo
    limite não existe (oscila), mas que nunca é negativo: quando o limite não
    decide (oscilação, None, 0, negativo ou -oo), tenta um intervalo
    garantido (reaproveitando `intervalo_limitado`, de tecnicas.py): se o
    argumento nunca sai de um intervalo cujo mínimo é estritamente positivo,
    está seguro em qualquer x, mesmo sem ter limite."""
    limite = limite_da_parte(argumento, ponto)
    if limite == sp.oo:
        return True
    if limite is not None and limite.is_finite and limite.is_positive:
        return True
    intervalo = intervalo_limitado(argumento)
    return intervalo is not None and intervalo[0].is_positive is True


def _definida_perto_do_infinito(expressao: sp.Expr, ponto: sp.Expr) -> bool:
    """Checagem simbólica (sem amostragem numérica) de que nenhuma parte da
    expressão que restringe o domínio real (log, potência de expoente
    racional não inteiro) pode cair fora do domínio perto do infinito
    pedido. Usada antes de aceitar um valor "sem indeterminação": o sp.limit
    da expressão inteira pode sair real "por coincidência" (a parte que daria
    complexa é dominada/some na expansão assintótica), mesmo que a função não
    seja real em nenhum ponto perto do infinito pedido — por exemplo
    raiz(x)+x^2 em -infinito, ou raiz(sen(x/10)) em +infinito, cujo argumento
    oscila para sempre e fica negativo (fora do domínio) repetidamente,
    nunca "a partir de um certo ponto". Sem log nem potência fracionária, a
    checagem passa de vez (nada restringe o domínio)."""
    return all(
        _argumento_seguro_no_infinito(arg, ponto)
        for arg in _argumentos_restritos(expressao)
    )


def substituir(expressao: sp.Expr, ponto: sp.Expr) -> tuple[sp.Expr | None, str]:
    """Tenta f(ponto). Devolve (valor, "") ou (None, motivo da falha)."""
    if expressao.has(*FUNCOES_DESCONTINUAS):
        return None, "a função tem saltos (piso, teto ou sinal), então não vale substituir."
    if _tem_zero_elevado_a_zero(expressao, ponto):
        return None, "aparece 0^0, que é uma indeterminação."
    valor = sp.simplify(expressao.subs(x, ponto))
    if valor.has(sp.nan):
        return None, "aparece uma indeterminação (como 0/0)."
    if valor.has(sp.zoo, sp.oo, -sp.oo):
        return None, "aparece uma divisão por zero ou um valor infinito."
    if valor.has(sp.I) or valor.is_real is False:
        return None, "o ponto está fora do domínio da função (resultado não real)."
    if _pode_sair_dos_reais(expressao) and lados_definidos(expressao, ponto) == []:
        # f(ponto) dá real por coincidência, mas a função não é real ao redor
        return None, (
            "a conta dá um número, mas a função não está definida (nos reais) "
            "nem à esquerda nem à direita do ponto, então não há limite a calcular."
        )
    return valor, ""


TAMANHO_MAXIMO_CONFERENCIA = 300  # acima disso (sp.count_ops) não conferimos


def conferir_com_sympy(
    expressao: sp.Expr, ponto: sp.Expr, valor: sp.Expr, lado: str = "+-"
) -> bool | None:
    """Compara o valor com sp.limit. `lado` é "+", "-" ou "+-" (os dois lados,
    padrão); use "+" ou "-" para limites de um lado só. Devolve None se a
    expressão for grande demais ou se o SymPy não conseguir calcular."""
    if sp.count_ops(expressao) > TAMANHO_MAXIMO_CONFERENCIA:
        return None
    if lado == "+-" and ponto.is_finite:
        # função definida só de um lado: compara com o limite desse lado
        lados = lados_definidos(expressao, ponto)
        if lados is None:
            return None
        if len(lados) == 1:
            lado = lados[0]
    esperado = limite_seguro(expressao, ponto, lado if ponto.is_finite else None)
    if esperado is None or esperado.has(sp.nan, sp.zoo, sp.AccumBounds):
        return None
    if esperado == valor:
        return True
    if esperado.is_infinite or valor.is_infinite:
        return False
    return bool(sp.simplify(esperado - valor) == 0)


def _continuar(
    original: sp.Expr, ponto: sp.Expr, nova: sp.Expr, base: list[Passo],
    passos_tecnica: list[Passo], profundidade: int,
    multiplicador: sp.Expr = sp.Integer(1), exponencial: bool = False,
    ponto_sub: sp.Expr | None = None,
) -> Resultado:
    """Resolve a expressão transformada por uma técnica e confere com o SymPy.
    Se a técnica não conclui, ou o valor diverge do sp.limit, descarta os
    passos da técnica e acrescenta um passo honesto no lugar. `exponencial`
    é usado pela técnica de potências (f^g = e^(g·ln f)): o valor final é
    e elevado a (multiplicador vezes o valor da subexpressão) — o
    multiplicador aqui é a constante numérica tirada do expoente (ex.: o 2
    de 2x), não o fator de um limite fundamental."""
    sub = resolver(nova, ponto if ponto_sub is None else ponto_sub, profundidade + 1)
    if not (sub.resolvido and sub.existe):
        return Resultado(
            resolvido=False, passos=base + [passos.passo_tecnica_sem_conclusao("sem_conclusao")]
        )
    if exponencial:
        valor = sp.simplify(sp.exp(multiplicador * sub.valor))
    else:
        valor = sp.simplify(multiplicador * sub.valor)
    validado = conferir_com_sympy(original, ponto, valor)
    if validado is False:
        return Resultado(
            resolvido=False, validado=False,
            passos=base + [passos.passo_tecnica_sem_conclusao("divergiu")],
        )
    if validado is None and ponto.is_finite:
        # sem confirmação independente não afirmamos o valor de uma técnica
        return Resultado(
            resolvido=False,
            passos=base + [passos.passo_tecnica_sem_conclusao("nao_confirmado")],
        )
    corpo_sub = sub.passos[1:]  # o 1º repete o limite já mostrado
    if corpo_sub and corpo_sub[-1].titulo == "Resultado":
        # sub já terminou com o próprio "Resultado" (ela também passou por
        # _continuar, ou por uma técnica de ponto infinito); seria repetir o
        # mesmo passo (ou um valor intermediário) antes do "Resultado" de
        # fora, que já mostra o valor final — então descartamos o da sub.
        corpo_sub = corpo_sub[:-1]
    lista = base + passos_tecnica + corpo_sub
    lista.append(passos.passo_resultado(original, ponto, valor))
    return Resultado(
        resolvido=True, existe=True, valor=valor, passos=lista, validado=validado
    )


def _resolver_por_parcelas(
    expressao: sp.Expr, ponto: sp.Expr, separacao, base: list[Passo], profundidade: int,
) -> Resultado:
    """Resolve cada parcela (raiz − parte linear) e o polinômio que sobra, e
    soma. Só vale se todos os limites forem finitos (senão a soma poderia ser
    ∞ − ∞ outra vez) e se o total confere com o SymPy."""
    lista = base + [passos.passo_separar_raizes(expressao, ponto, separacao)]
    falha = Resultado(
        resolvido=False, passos=base + [passos.passo_tecnica_sem_conclusao("sem_conclusao")])
    valores = []
    for _, _, parcela in separacao.pecas:
        sub = resolver(parcela, ponto, profundidade + 1)
        if not (sub.resolvido and sub.existe and sub.valor.is_finite):
            return falha
        valores.append(sub.valor)
        lista += sub.passos
    resto_valor = limite_da_parte(separacao.resto, ponto) if separacao.resto != 0 else sp.Integer(0)
    if resto_valor is None or not resto_valor.is_finite:
        return falha
    total = sp.simplify(sum(valores, sp.Integer(0)) + resto_valor)
    validado = conferir_com_sympy(expressao, ponto, total)
    if validado is not True:
        return Resultado(
            resolvido=False, validado=validado,
            passos=base + [passos.passo_tecnica_sem_conclusao(
                "divergiu" if validado is False else "nao_confirmado")],
        )
    lista.append(passos.passo_soma_das_parcelas(expressao, ponto, valores, resto_valor, total))
    lista.append(passos.passo_resultado(expressao, ponto, total))
    return Resultado(resolvido=True, existe=True, valor=total, passos=lista, validado=True)


def _por_laterais(expressao: sp.Expr, ponto: sp.Expr, base: list[Passo]) -> Resultado | None:
    """Compara os limites laterais (só os lados onde a função existe). Cobre
    k/0 (com análise de sinal), laterais diferentes e domínio de um lado só."""
    if not ponto.is_finite:
        return None
    laterais = calcular_laterais(expressao, ponto)
    if laterais is None:
        return None
    conclusao = concluir(laterais)
    lista = base + [passos.passo_laterais(expressao, ponto, laterais)]
    analises = analisar_sinais(expressao, ponto, laterais)
    if analises:
        lista.append(passos.passo_analise_de_sinal(expressao, ponto, analises))
    lista.append(passos.passo_conclusao_laterais(expressao, ponto, laterais, conclusao))
    return Resultado(
        resolvido=True, existe=conclusao.existe, valor=conclusao.valor, passos=lista,
        validado=True if analises else None,
        esquerda=laterais.esquerda, direita=laterais.direita,
    )


def _ou_laterais(
    falha: Resultado, expressao: sp.Expr, ponto: sp.Expr, base: list[Passo]
) -> Resultado:
    """Se a técnica resolveu, devolve o resultado dela; senão tenta os laterais
    (sem os passos descartados da técnica) e, se também não der, devolve a falha.
    Quando a técnica divergiu do SymPy (validado False), mantém a falha honesta."""
    if falha.resolvido or falha.validado is False:
        return falha  # divergência com o SymPy não se esconde atrás dos laterais
    return _por_laterais(expressao, ponto, base) or falha


def _decimais_para_racionais(expr: sp.Expr) -> sp.Expr:
    """0.5 vira 1/2: a entrada decimal é exata para o aluno."""
    return expr.xreplace({f: sp.Rational(str(f)) for f in expr.atoms(sp.Float)})


def _preencher_laterais(resultado: Resultado, expressao: sp.Expr, ponto: sp.Expr) -> Resultado:
    """Garante os laterais no resultado final de um ponto finito (a API os mostra)."""
    if not (ponto.is_finite and resultado.resolvido and resultado.existe):
        return resultado
    if resultado.esquerda is None and resultado.direita is None:
        # o limite existe: vale o mesmo em cada lado onde a função está definida
        lados = lados_definidos(expressao, ponto) or []
        if "-" in lados:
            resultado.esquerda = resultado.valor
        if "+" in lados:
            resultado.direita = resultado.valor
    return resultado


def resolver(expressao: sp.Expr, ponto: sp.Expr, profundidade: int = 0) -> Resultado:
    resultado = _resolver(expressao, ponto, profundidade)
    if profundidade == 0:
        resultado = _preencher_laterais(
            resultado, _decimais_para_racionais(expressao), _decimais_para_racionais(ponto))
    return resultado


def _resolver(expressao: sp.Expr, ponto: sp.Expr, profundidade: int) -> Resultado:
    if profundidade == 0:
        expressao = _decimais_para_racionais(expressao)
        ponto = _decimais_para_racionais(ponto)
    lista = [passos.passo_funcao_dada(expressao, ponto)]

    if ponto.is_finite:
        valor, motivo = substituir(expressao, ponto)
        if valor is not None:
            lista.append(passos.passo_substituicao_direta(expressao, ponto, valor))
            return Resultado(resolvido=True, existe=True, valor=valor, passos=lista)
        lista.append(passos.passo_substituicao_sem_resultado(expressao, ponto, motivo))

    if not ponto.is_finite:
        # Polinômio puro: o termo de maior grau decide, sem depender de
        # "forma" (que classificaria x**3 - x como "oo-oo" por engano, já
        # que o termo dominante sempre resolve um polinômio nesse caso).
        dominante = termo_dominante(expressao, ponto)
        if dominante is not None:
            tecnica = [passos.passo_termo_dominante(expressao, ponto, dominante)]
            validado = conferir_com_sympy(expressao, ponto, dominante.valor)
            if validado:
                lista_final = lista + tecnica
                lista_final.append(passos.passo_resultado(expressao, ponto, dominante.valor))
                return Resultado(
                    resolvido=True, existe=True, valor=dominante.valor,
                    passos=lista_final, validado=True,
                )
            motivo_falha = "divergiu" if validado is False else "nao_confirmado"
            return Resultado(
                resolvido=False, validado=validado,
                passos=lista + tecnica + [passos.passo_tecnica_sem_conclusao(motivo_falha)],
            )

        # Não é polinômio puro: pode ser uma função racional (quociente de
        # polinômios), que é resolvida dividindo pela maior potência.
        divisao = divisao_maior_potencia(expressao, ponto)
        if divisao is not None:
            tecnica = [
                passos.passo_divisao_maior_potencia(expressao, ponto, divisao),
                passos.passo_conclusao_divisao_maior_potencia(expressao, ponto, divisao),
            ]
            validado = conferir_com_sympy(expressao, ponto, divisao.valor)
            if validado:
                lista_final = lista + tecnica
                lista_final.append(passos.passo_resultado(expressao, ponto, divisao.valor))
                return Resultado(
                    resolvido=True, existe=True, valor=divisao.valor,
                    passos=lista_final, validado=True,
                )
            motivo_falha = "divergiu" if validado is False else "nao_confirmado"
            return Resultado(
                resolvido=False, validado=validado,
                passos=lista + tecnica + [passos.passo_tecnica_sem_conclusao(motivo_falha)],
            )

        # Nem polinômio puro, nem função racional: pode ser um numerador
        # limitado (sen, cos, constantes...) sobre algo que cresce sem
        # limite, caso em que o teorema do confronto dá o limite 0.
        limitada = limitada_sobre_infinito(expressao, ponto)
        if limitada is not None:
            tecnica = [
                passos.passo_funcao_limitada(expressao, ponto, limitada),
                passos.passo_confronto_limitada_sobre_infinito(expressao, ponto, limitada),
            ]
            validado = conferir_com_sympy(expressao, ponto, limitada.valor)
            if validado:
                lista_final = lista + tecnica
                lista_final.append(passos.passo_resultado(expressao, ponto, limitada.valor))
                return Resultado(
                    resolvido=True, existe=True, valor=limitada.valor,
                    passos=lista_final, validado=True,
                )
            motivo_falha = "divergiu" if validado is False else "nao_confirmado"
            return Resultado(
                resolvido=False, validado=validado,
                passos=lista + tecnica + [passos.passo_tecnica_sem_conclusao(motivo_falha)],
            )

    forma = identificar_forma(expressao, ponto)
    if forma is not None:
        lista.append(passos.passo_forma_indeterminada(expressao, ponto, forma))
    elif not ponto.is_finite:
        # x -> ±∞ e nenhuma forma indeterminada foi reconhecida: não há
        # infinitos ou zeros "disputando" o resultado (por exemplo, e^x, ln x
        # ou x^5 sozinhos, ou uma combinação que não bate em nenhum padrão de
        # formas.py). O comportamento de cada parte já decide o valor direto.
        valor = limite_da_parte(expressao, ponto)
        if valor is not None and _definida_perto_do_infinito(expressao, ponto):
            tecnica = [passos.passo_sem_indeterminacao(expressao, ponto, valor)]
            lista_final = lista + tecnica + [passos.passo_resultado(expressao, ponto, valor)]
            return Resultado(
                resolvido=True, existe=True, valor=valor, passos=lista_final, validado=True,
            )

    if forma in ("0/0", "oo/oo") and profundidade < PROFUNDIDADE_MAXIMA:
        if forma == "0/0":
            fatoracao = fatorar_e_cancelar(expressao, ponto)
            if fatoracao is not None:
                tecnica = [
                    passos.passo_fatoracao(
                        expressao, ponto, fatoracao.numerador, fatoracao.denominador,
                        fatoracao.fator_comum),
                    passos.passo_cancelamento(
                        fatoracao.fator_comum, fatoracao.simplificada,
                        fatoracao.numerador, fatoracao.denominador, ponto),
                ]
                falha = _continuar(
                    expressao, ponto, fatoracao.simplificada, lista, tecnica, profundidade)
                return _ou_laterais(falha, expressao, ponto, lista)

            racionalizacao = racionalizar(expressao, ponto)
            if racionalizacao is not None:
                tecnica = [
                    passos.passo_conjugado(racionalizacao),
                    passos.passo_multiplicacao_conjugado(expressao, ponto, racionalizacao),
                    passos.passo_simplificacao_racionalizacao(
                        expressao, ponto, racionalizacao),
                ]
                falha = _continuar(
                    expressao, ponto, racionalizacao.simplificada, lista, tecnica,
                    profundidade)
                return _ou_laterais(falha, expressao, ponto, lista)

            fundamentais = aplicar_limites_fundamentais(expressao, ponto)
            if fundamentais is not None:
                tecnica = [passos.passo_limite_fundamental(b, ponto) for b in fundamentais.blocos]
                tecnica.append(passos.passo_ajuste_fundamental(expressao, ponto, fundamentais))
                tecnica.append(passos.passo_produto_de_limites(expressao, ponto, fundamentais))
                falha = _continuar(
                    expressao, ponto, fundamentais.resto, lista, tecnica, profundidade,
                    multiplicador=fundamentais.fator)
                return _ou_laterais(falha, expressao, ponto, lista)

        if forma == "oo/oo":
            nova_sinal = mudar_sinal_de_x(expressao, ponto)
            if nova_sinal is not None:
                tecnica = [passos.passo_mudanca_de_sinal(expressao, ponto, nova_sinal)]
                falha = _continuar(
                    expressao, ponto, nova_sinal, lista, tecnica, profundidade,
                    ponto_sub=sp.oo)
                return _ou_laterais(falha, expressao, ponto, lista)
            radical = dividir_pela_maior_potencia_com_raiz(expressao, ponto)
            if radical is not None:
                tecnica = [passos.passo_divisao_potencia_radical(expressao, ponto, radical)]
                falha = _continuar(
                    expressao, ponto, radical.nova, lista, tecnica, profundidade)
                return _ou_laterais(falha, expressao, ponto, lista)

        # L'Hôpital: último recurso para 0/0 (as técnicas acima são mais
        # diretas quando se aplicam); para ∞/∞, que elas não cobrem, é a
        # primeira tentativa.
        lhopital = aplicar_lhopital(expressao, ponto)
        if lhopital is not None:
            tecnica = [passos.passo_lhopital(expressao, ponto, forma, lhopital)]
            falha = _continuar(
                expressao, ponto, lhopital.nova, lista, tecnica, profundidade)
            return _ou_laterais(falha, expressao, ponto, lista)

    if forma == "oo-oo" and profundidade < PROFUNDIDADE_MAXIMA:
        dc = denominador_comum(expressao, ponto)
        if dc is not None:
            tecnica = [passos.passo_denominador_comum(expressao, ponto, dc)]
            falha = _continuar(expressao, ponto, dc.combinada, lista, tecnica, profundidade)
            return _ou_laterais(falha, expressao, ponto, lista)

        racionalizacao_oo = racionalizar_oo_menos_oo(expressao, ponto)
        if racionalizacao_oo is not None:
            tecnica = [passos.passo_racionalizacao_infinita(expressao, ponto, racionalizacao_oo)]
            falha = _continuar(
                expressao, ponto, racionalizacao_oo.nova, lista, tecnica, profundidade)
            return _ou_laterais(falha, expressao, ponto, lista)

    if forma == "oo-oo" and profundidade < PROFUNDIDADE_MAXIMA:
        separacao = separar_raizes(expressao, ponto)
        if separacao is not None:
            return _ou_laterais(
                _resolver_por_parcelas(expressao, ponto, separacao, lista, profundidade),
                expressao, ponto, lista)

    if forma == "0*oo" and profundidade < PROFUNDIDADE_MAXIMA:
        racionalizacao_fator = racionalizar_oo_menos_oo(expressao, ponto)
        if racionalizacao_fator is not None:
            tecnica = [
                passos.passo_racionalizacao_infinita(expressao, ponto, racionalizacao_fator)]
            falha = _continuar(
                expressao, ponto, racionalizacao_fator.nova, lista, tecnica, profundidade)
            return _ou_laterais(falha, expressao, ponto, lista)
        pq = produto_como_quociente(expressao, ponto)
        if pq is not None:
            tecnica = [passos.passo_produto_como_quociente(expressao, ponto, pq)]
            falha = _continuar(expressao, ponto, pq.nova, lista, tecnica, profundidade)
            return _ou_laterais(falha, expressao, ponto, lista)

    if forma in ("1^oo", "0^0", "oo^0") and profundidade < PROFUNDIDADE_MAXIMA:
        potencia = potencia_para_exponencial(expressao, ponto)
        if potencia is not None:
            tecnica = [passos.passo_potencia_exponencial(expressao, ponto, forma, potencia)]
            falha = _continuar(
                expressao, ponto, potencia.nova, lista, tecnica, profundidade,
                multiplicador=potencia.coeficiente, exponencial=True)
            return _ou_laterais(falha, expressao, ponto, lista)

    return _ou_laterais(Resultado(resolvido=False, passos=lista), expressao, ponto, lista)
