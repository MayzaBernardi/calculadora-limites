"""Técnicas de resolução. Aqui só se aplica a técnica; os passos ficam em passos.py."""
from dataclasses import dataclass

import sympy as sp

from app.motor.entrada import x
from app.motor.formas import lados_definidos, limite_da_parte
from app.motor.seguro import limite_seguro

# Acima disso o factor do SymPy fica lento demais (grau 300 leva ~5 s; grau 100 leva menos de 1 s).
GRAU_MAXIMO = 100


@dataclass
class Fatoracao:
    numerador: sp.Expr          # numerador fatorado
    denominador: sp.Expr        # denominador fatorado
    fator_comum: sp.Expr        # fator que zera no ponto e será cancelado
    simplificada: sp.Expr       # expressão depois do cancelamento


def _fator_monico_fatorado(polinomio: sp.Expr) -> sp.Expr:
    """Forma mônica (coeficiente líder 1) de `polinomio`, mas mantendo cada
    fator irredutível fatorado (ex.: (x - 1)**2, não x**2 - 2*x + 1). Chamar
    sp.factor direto no mônico às vezes expande fração para fora (ex.: com
    coeficientes racionais, (2*x - 1)/2 em vez de x - 1/2); aqui tornamos cada
    fator da fatoração mônico individualmente, o que evita isso."""
    _, fatores = sp.factor_list(polinomio)
    partes = [sp.Poly(f, x).monic().as_expr() ** mult for f, mult in fatores]
    return sp.Mul(*partes) if partes else sp.Integer(1)


def fatorar_e_cancelar(expressao: sp.Expr, ponto: sp.Expr) -> Fatoracao | None:
    """Fatora numerador e denominador de uma função racional e cancela o fator
    comum que se anula em `ponto`. Devolve None se a técnica não se aplica."""
    if not ponto.is_finite:
        return None
    numerador, denominador = sp.fraction(expressao)
    if denominador == 1 and expressao.is_Add:
        # together() já cancela fatores, então só entra quando não há fração explícita
        numerador, denominador = sp.fraction(sp.together(expressao))
    if not (numerador.is_polynomial(x) and denominador.is_polynomial(x)):
        return None
    if denominador.is_number:
        return None
    if max(sp.degree(numerador, x), sp.degree(denominador, x)) > GRAU_MAXIMO:
        return None
    comum = sp.gcd(numerador, denominador)
    if not comum.has(x) or sp.simplify(comum.subs(x, ponto)) != 0:
        return None
    num_fat = sp.factor(numerador)
    den_fat = sp.factor(denominador)
    simplificada = sp.cancel(sp.Mul(num_fat, 1 / den_fat, evaluate=False))
    if simplificada == expressao:
        return None
    # Fator mônico (x - 2 em vez de 2x - 4) e fatorado (ex.: (x - 1)**2 em vez
    # de x**2 - 2*x + 1), para bater com a forma exibida em num_fat/den_fat.
    fator = _fator_monico_fatorado(comum)
    return Fatoracao(num_fat, den_fat, fator, simplificada)


@dataclass
class Racionalizacao:
    alvo: str                   # "numerador" ou "denominador"
    com_raiz: sp.Expr           # fator binomial com raiz que se anula no ponto
    com_raiz_exib: sp.Expr      # o mesmo, na ordem em que aparece escrito
    conjugado: sp.Expr
    conjugado_exib: sp.Expr     # conjugado com os termos na mesma ordem
    primeiro: sp.Expr           # P em (P - Q)(P + Q)
    segundo: sp.Expr            # Q
    produto: sp.Expr            # P² - Q², já simplificado
    numerador: sp.Expr          # numerador depois de multiplicar
    denominador: sp.Expr        # denominador depois de multiplicar
    simplificada: sp.Expr       # expressão depois de cancelar
    fator_cancelado: sp.Expr | None  # fator comum que foi cancelado
    outros_fatores: sp.Expr     # o que multiplica o fator com raiz no mesmo lado
    raiz_nos_dois_lados: bool   # a outra parte da fração ainda tem raiz


def _tem_raiz(parte: sp.Expr) -> bool:
    """Há potência de expoente fracionário que depende de x?"""
    return any(
        p.exp.is_Rational and not p.exp.is_Integer and p.has(x)
        for p in parte.atoms(sp.Pow)
    )


def _raizes_quadradas_de_polinomios(parte: sp.Expr) -> bool:
    """Todas as raízes que dependem de x são sqrt de polinômio?"""
    for p in parte.atoms(sp.Pow):
        if p.has(x) and p.exp.is_Rational and not p.exp.is_Integer:
            if p.exp != sp.Rational(1, 2) or not p.base.is_polynomial(x):
                return False
    return True


def _binomio_que_zera(lado: sp.Expr, ponto: sp.Expr):
    """Acha, em `lado` (produto de fatores), o único binômio com raiz que se
    anula em `ponto`. Devolve (binômio, demais fatores) ou None."""
    candidatos = []
    for fator in sp.Mul.make_args(lado):
        if fator.is_Add and len(fator.args) == 2 and _tem_raiz(fator):
            if sp.simplify(fator.subs(x, ponto)) == 0:
                candidatos.append(fator)
    if len(candidatos) != 1:
        return None
    demais = [f for f in sp.Mul.make_args(lado) if f is not candidatos[0]]
    return candidatos[0], sp.Mul(*demais)


def racionalizar(expressao: sp.Expr, ponto: sp.Expr) -> Racionalizacao | None:
    """Multiplica pelo conjugado do binômio com raiz quadrada que zera no ponto.
    Se há raiz no numerador e no denominador, começa pelo numerador; a nova
    expressão volta ao resolvedor, que racionaliza o denominador na sequência.
    Devolve None (sem erro) se a técnica não se aplica."""
    if not ponto.is_finite or sp.count_ops(expressao) > 100:
        return None
    if expressao.atoms(sp.Function) or not _raizes_quadradas_de_polinomios(expressao):
        return None
    numerador, denominador = sp.fraction(expressao)
    if denominador == 1:
        return None
    raiz_num, raiz_den = _tem_raiz(numerador), _tem_raiz(denominador)
    if not (raiz_num or raiz_den):
        return None
    achado = _binomio_que_zera(numerador, ponto) if raiz_num else None
    alvo = "numerador"
    if achado is None:
        achado = _binomio_que_zera(denominador, ponto) if raiz_den else None
        alvo = "denominador"
    if achado is None:
        return None
    binomio, resto = achado
    outra = denominador if alvo == "numerador" else numerador

    termos = binomio.as_ordered_terms()
    t1, t2 = termos
    neg1, neg2 = t1.could_extract_minus_sign(), t2.could_extract_minus_sign()
    if neg1 and neg2:
        return None
    # O conjugado troca o sinal do termo que vem subtraído (ou do 2º, numa soma),
    # de modo que binômio · conjugado = primeiro² − segundo².
    if neg2:
        primeiro, segundo, termos_conj = t1, -t2, (t1, -t2)
    elif neg1:
        primeiro, segundo, termos_conj = t2, -t1, (-t1, t2)
    else:
        primeiro, segundo, termos_conj = t1, t2, (t1, -t2)
    conjugado = sp.Add(*termos_conj)
    conjugado_exib = sp.Add(*termos_conj, evaluate=False)

    produto = sp.expand(primeiro**2 - segundo**2)
    if _tem_raiz(produto) or not produto.is_polynomial(x) or produto == 0:
        return None

    if alvo == "numerador":
        novo_num = sp.Mul(resto, produto)
        novo_den = sp.Mul(outra, conjugado, evaluate=False)
    else:
        novo_num = sp.Mul(outra, conjugado, evaluate=False)
        novo_den = sp.Mul(resto, produto)
    # Cancela só o fator polinomial comum (o SymPy não cancela direito quando x e
    # sqrt(x) aparecem juntos); sem polinômio, mantém o produto sem cancelar.
    fator = None
    fora, dentro = outra, produto  # fator de `outra` e o produto notável
    if outra.is_polynomial(x):
        comum = sp.gcd(produto, outra)
        if comum.has(x):
            fator = comum
            fora, dentro = sp.cancel(outra / comum), sp.cancel(produto / comum)
    if alvo == "numerador":
        simplificada = sp.Mul(resto, dentro) / sp.Mul(fora, conjugado)
    else:
        simplificada = sp.Mul(fora, conjugado) / sp.Mul(resto, dentro)
    if simplificada == expressao:
        return None
    return Racionalizacao(
        alvo, binomio, sp.Add(*termos, evaluate=False), conjugado, conjugado_exib,
        primeiro, segundo, produto, novo_num, novo_den, simplificada, fator,
        resto, _tem_raiz(outra),
    )


@dataclass
class TermoDominante:
    polinomio: sp.Expr          # polinômio original, expandido
    grau: int                   # grau do termo que domina (0: polinômio constante)
    coeficiente_lider: sp.Expr  # coeficiente desse termo
    termo: sp.Expr              # o termo de maior grau (coeficiente_lider · x**grau)
    valor: sp.Expr              # oo, -oo, ou o próprio valor (caso constante)


def termo_dominante(expressao: sp.Expr, ponto: sp.Expr) -> TermoDominante | None:
    """Polinômio puro em x com x -> +oo ou x -> -oo: o termo de maior grau
    "domina" o comportamento (os de grau menor ficam desprezíveis), então o
    limite do polinômio é o limite desse termo. O sinal do resultado vem do
    coeficiente líder, da paridade do grau e do sentido do infinito: se x ->
    +oo, x**grau é sempre positivo; se x -> -oo, x**grau é positivo quando o
    grau é par e negativo quando é ímpar. Polinômio constante (sem x depois de
    expandir) é um caso trivial, sem termo que domine: o valor não depende de
    x. Devolve None se a técnica não se aplica."""
    if ponto not in (sp.oo, -sp.oo) or not expressao.is_polynomial(x):
        return None
    polinomio = sp.expand(expressao)
    if not polinomio.has(x):
        return TermoDominante(polinomio, 0, polinomio, polinomio, polinomio)
    poly = sp.Poly(polinomio, x)
    grau = poly.degree()
    coeficiente = poly.LC()
    termo = coeficiente * x**grau
    sinal_coeficiente = 1 if coeficiente.is_positive else -1
    sinal_xn = 1 if ponto == sp.oo or grau % 2 == 0 else -1
    valor = sp.oo if sinal_coeficiente * sinal_xn > 0 else -sp.oo
    return TermoDominante(polinomio, grau, coeficiente, termo, valor)


@dataclass
class DivisaoMaiorPotencia:
    numerador: sp.Expr              # numerador original (polinômio), expandido
    denominador: sp.Expr            # denominador original (polinômio), expandido
    grau_numerador: int
    grau_denominador: int
    coeficiente_numerador: sp.Expr  # coeficiente líder do numerador
    coeficiente_denominador: sp.Expr  # coeficiente líder do denominador
    numerador_dividido: sp.Expr     # numerador após dividir por x**grau_denominador
    denominador_dividido: sp.Expr   # denominador após a mesma divisão
    caso: str                       # "menor", "igual" ou "maior" (grau do num. vs do den.)
    valor: sp.Expr                  # 0, razão dos coeficientes líderes, ou ±oo


def divisao_maior_potencia(
    expressao: sp.Expr, ponto: sp.Expr
) -> DivisaoMaiorPotencia | None:
    """Função racional (polinômio sobre polinômio, os dois dependendo de x) com
    x -> +oo ou -oo: dividimos numerador e denominador pela maior potência de
    x que aparece no denominador. Os termos da forma c/x^k (k > 0) tendem a 0,
    então só sobra o que não depende de x (ou, se o grau do numerador for
    maior, um termo que ainda cresce sem limite). Três casos: grau do
    numerador menor que o do denominador (limite 0), igual (razão dos
    coeficientes líderes) ou maior (±oo, com o mesmo raciocínio de sinal do
    termo_dominante: sinal do coeficiente combinado com a paridade do grau
    restante e o sentido do infinito). Devolve None se a técnica não se
    aplica (por exemplo, se não é uma fração racional em x dos dois lados,
    como em k/x, que fica para outra técnica)."""
    if ponto not in (sp.oo, -sp.oo):
        return None
    numerador, denominador = sp.fraction(expressao)
    if denominador == 1 and expressao.is_Add:
        numerador, denominador = sp.fraction(sp.together(expressao))
    if denominador == 1 or denominador.is_number:
        return None
    if not (numerador.is_polynomial(x) and denominador.is_polynomial(x)):
        return None
    if max(sp.degree(numerador, x), sp.degree(denominador, x)) > GRAU_MAXIMO:
        return None
    numerador = sp.expand(numerador)
    denominador = sp.expand(denominador)
    if not numerador.has(x) or not denominador.has(x):
        # k/polinômio ou polinômio/k: não é ∞/∞, fica para outra técnica
        # (a de função limitada sobre infinito).
        return None
    poly_n, poly_d = sp.Poly(numerador, x), sp.Poly(denominador, x)
    grau_n, grau_d = poly_n.degree(), poly_d.degree()
    coeficiente_n, coeficiente_d = poly_n.LC(), poly_d.LC()

    potencia = x**grau_d
    numerador_dividido = sp.expand(numerador / potencia)
    denominador_dividido = sp.expand(denominador / potencia)

    if grau_n < grau_d:
        caso, valor = "menor", sp.Integer(0)
    elif grau_n == grau_d:
        caso, valor = "igual", coeficiente_n / coeficiente_d
    else:
        caso = "maior"
        grau_restante = grau_n - grau_d
        razao = coeficiente_n / coeficiente_d
        sinal_coeficiente = 1 if razao.is_positive else -1
        sinal_xn = 1 if ponto == sp.oo or grau_restante % 2 == 0 else -1
        valor = sp.oo if sinal_coeficiente * sinal_xn > 0 else -sp.oo

    return DivisaoMaiorPotencia(
        numerador, denominador, grau_n, grau_d, coeficiente_n, coeficiente_d,
        numerador_dividido, denominador_dividido, caso, valor,
    )


def _intervalo_produto(a: tuple[sp.Expr, sp.Expr], b: tuple[sp.Expr, sp.Expr]):
    """Intervalo do produto de dois intervalos [a0, a1] e [b0, b1]: o mínimo e
    o máximo estão entre os 4 produtos dos extremos (multiplicação de
    intervalos), porque o produto é monótono em cada extremo separadamente."""
    produtos = [a[0] * b[0], a[0] * b[1], a[1] * b[0], a[1] * b[1]]
    return sp.Min(*produtos), sp.Max(*produtos)


def intervalo_limitado(expressao: sp.Expr) -> tuple[sp.Expr, sp.Expr] | None:
    """Se a expressão fica sempre entre dois números fixos (para todo x real),
    devolve esse intervalo [mínimo, máximo]; senão, None. Reconhece: números
    (intervalo degenerado, min = max), sen e cos de qualquer argumento
    (sempre entre -1 e 1, mesmo que o argumento cresça sem limite), soma de
    partes limitadas e produto de partes limitadas (cada fator, mesmo
    dependendo de x, pode ter seu próprio intervalo conhecido; o intervalo do
    produto vem da multiplicação de intervalos, com os 4 produtos dos
    extremos). Não é exaustivo: não reconhece, por exemplo, potências.
    Pública porque também é usada em resolvedor.py para checar domínio perto
    do infinito."""
    if not expressao.has(x):
        return expressao, expressao
    if expressao.func in (sp.sin, sp.cos):
        return sp.Integer(-1), sp.Integer(1)
    if expressao.is_Add:
        intervalos = [intervalo_limitado(termo) for termo in expressao.args]
        if any(i is None for i in intervalos):
            return None
        minimo = sp.Add(*(i[0] for i in intervalos))
        maximo = sp.Add(*(i[1] for i in intervalos))
        return minimo, maximo
    if expressao.is_Mul:
        intervalos = [intervalo_limitado(fator) for fator in expressao.args]
        if any(i is None for i in intervalos):
            return None  # algum fator não tem intervalo conhecido
        minimo, maximo = intervalos[0]
        for intervalo in intervalos[1:]:
            minimo, maximo = _intervalo_produto((minimo, maximo), intervalo)
        return minimo, maximo
    return None


@dataclass
class LimitadaSobreInfinito:
    parte_limitada: sp.Expr          # g(x): fica entre dois números fixos
    parte_infinita: sp.Expr          # h(x): tende a +oo ou -oo
    minimo: sp.Expr                  # cota inferior conhecida de g(x)
    maximo: sp.Expr                  # cota superior conhecida de g(x)
    cota: sp.Expr                    # C = máximo de |mínimo| e |máximo|
    valor_parte_infinita: sp.Expr    # oo ou -oo
    numerador_original: sp.Expr | None = None    # antes de mover um fator ao denominador
    denominador_original: sp.Expr | None = None  # (None se não precisou mover nada)
    fator_movido: sp.Expr | None = None          # fator do numerador que foi para o denominador
    valor: sp.Expr = sp.Integer(0)   # o limite do quociente é sempre 0


def _separar_parte_limitada(numerador: sp.Expr) -> tuple[sp.Expr, sp.Expr]:
    """Separa um produto em (produto dos fatores com intervalo limitado
    conhecido, produto dos demais fatores). Usada quando o numerador inteiro
    não é limitado, mas é um produto em que só uma parte é (ex.: x·cos(x):
    cos(x) é limitado, x não). Fatores sem intervalo conhecido, inclusive o
    próprio numerador quando ele não é um produto (como x sozinho), vão
    inteiros para o "resto"."""
    fatores = sp.Mul.make_args(numerador)
    limitados = [f for f in fatores if intervalo_limitado(f) is not None]
    resto = [f for f in fatores if intervalo_limitado(f) is None]
    parte_limitada = sp.Mul(*limitados) if limitados else sp.Integer(1)
    parte_resto = sp.Mul(*resto) if resto else sp.Integer(1)
    return parte_limitada, parte_resto


def limitada_sobre_infinito(
    expressao: sp.Expr, ponto: sp.Expr
) -> LimitadaSobreInfinito | None:
    """x -> +oo ou -oo, expressão da forma g(x)/h(x) em que h(x) tende a +oo
    ou -oo e g(x) é limitada perto do infinito: fica sempre entre dois
    números fixos, mesmo sem ter limite definido (como sen(x) e cos(x), que
    oscilam entre -1 e 1, mas nunca "explodem"), ou é apenas uma constante
    (caso particular de limitada). Pelo teorema do confronto,
    |g(x)/h(x)| <= C/|h(x)|, e o lado direito tende a 0 porque |h(x)| tende a
    +oo; logo g(x)/h(x) também tende a 0. Reconhece g(x) limitada nos casos
    cobertos por `intervalo_limitado` (inclusive produtos como sen(x)·cos(x),
    ambos limitados); quando o numerador é um produto em que só uma parte é
    limitada e o resto não (ex.: x·cos(x)/(x²+1): cos(x) é limitado, x não),
    "passa" esse resto para o denominador — dividir os dois pelo mesmo fator
    não muda o valor da fração — e tenta de novo com o que sobrou. Não cobre
    o caso em que é o denominador que oscila (como x/sen(x), que não tem
    limite e não deve ser tratado por esta técnica). Devolve None se a
    técnica não se aplica."""
    if ponto not in (sp.oo, -sp.oo):
        return None
    numerador, denominador = sp.fraction(expressao)
    if denominador == 1 or denominador.is_number or not denominador.has(x):
        return None
    intervalo = intervalo_limitado(numerador)
    numerador_original = denominador_original = fator_movido = None
    if intervalo is None:
        parte_limitada, resto = _separar_parte_limitada(numerador)
        if parte_limitada == 1 or resto == 1:
            return None  # nada limitado para separar, ou nada para mover
        intervalo = intervalo_limitado(parte_limitada)
        if intervalo is None:
            return None
        numerador_original, denominador_original = numerador, denominador
        fator_movido = resto
        numerador = parte_limitada
        denominador = sp.cancel(denominador / resto)
    minimo, maximo = intervalo
    valor_h = limite_seguro(denominador, ponto)
    if valor_h not in (sp.oo, -sp.oo):
        return None
    cota = sp.Max(sp.Abs(minimo), sp.Abs(maximo))
    return LimitadaSobreInfinito(
        numerador, denominador, minimo, maximo, cota, valor_h,
        numerador_original, denominador_original, fator_movido,
    )


@dataclass
class DenominadorComum:
    termos: list[sp.Expr]     # parcelas originais da soma/diferença
    combinada: sp.Expr        # a mesma expressão, como uma única fração
    numerador: sp.Expr
    denominador: sp.Expr


def denominador_comum(expressao: sp.Expr, ponto: sp.Expr) -> DenominadorComum | None:
    """∞ − ∞: reescreve a soma/diferença de termos como uma única fração
    (mesmo denominador). Isso troca a disputa entre dois infinitos de sinais
    opostos por uma nova forma (0/0, k/0 ou ∞/∞), que o resolvedor já sabe
    tratar recursivamente (fatoração, racionalização, limites fundamentais ou
    L'Hôpital). Devolve None se não há fração em nenhum termo (por exemplo,
    x - ln(x) ou sqrt(x²+x) - x, que ficam para a técnica do conjugado) ou se
    juntar os termos não mudou nada."""
    if not expressao.is_Add or sp.count_ops(expressao) > 100:
        return None
    termos = list(expressao.args)
    if not any(sp.fraction(termo)[1] != 1 for termo in termos):
        return None
    combinada = sp.together(expressao)
    if combinada == expressao:
        return None
    numerador, denominador = sp.fraction(combinada)
    if denominador == 1:
        return None
    return DenominadorComum(termos, combinada, numerador, denominador)


@dataclass
class RacionalizacaoInfinita:
    termo1: sp.Expr               # 1ª parcela da soma (ou a raiz, no caso de 3+ termos)
    termo2: sp.Expr               # 2ª parcela (ou a soma de todo o resto)
    conjugado: sp.Expr            # o que divide: termo1 - termo2 (índice 2) ou a² - ab + b² (índice 3)
    diferenca_quadrados: sp.Expr  # numerador novo, sem raiz: a² - b² (índice 2) ou a³ + b³ (índice 3)
    nova: sp.Expr                 # diferenca_quadrados / conjugado (vezes `externo`)
    indice: int = 2               # índice da raiz eliminada (2: quadrada, 3: cúbica)
    fator_original: sp.Expr | None = None  # a soma racionalizada, se for um fator de um produto
    externo: sp.Expr = sp.Integer(1)       # os demais fatores do produto


def _indice_da_raiz(termo: sp.Expr) -> int | None:
    """termo = c · P^(1/n), com c racional, P polinômio e n = 2 ou 3? Devolve n."""
    coeficiente, resto = termo.as_coeff_Mul()
    if not (resto.is_Pow and resto.exp.is_Rational and resto.base.is_polynomial(x)):
        return None
    if resto.exp in (sp.Rational(1, 2), sp.Rational(1, 3)):
        return int(1 / resto.exp)
    return None


def _racionalizar_soma(soma: sp.Expr) -> RacionalizacaoInfinita | None:
    if not soma.is_Add:
        return None
    radicais = [t for t in soma.args if _tem_raiz(t)]
    if not radicais:
        return None
    if len(soma.args) == 2:
        termo1, termo2 = soma.args
        if len(radicais) == 2 or _indice_da_raiz(radicais[0]) == 2:
            conjugado = termo1 - termo2
            if conjugado == 0:
                return None
            diferenca = sp.expand(termo1**2 - termo2**2)
            if not _tem_raiz(diferenca):
                return RacionalizacaoInfinita(
                    termo1, termo2, conjugado, diferenca, diferenca / conjugado)
        if len(radicais) == 2:
            return None
    if len(radicais) != 1:
        return None
    # uma só raiz e o resto polinomial (soma de 3 ou mais termos, ou raiz cúbica)
    termo1 = radicais[0]
    termo2 = sp.Add(*[t for t in soma.args if t is not termo1])
    indice = _indice_da_raiz(termo1)
    if indice == 2:
        conjugado = termo1 - termo2
        numerador = sp.expand(termo1**2 - termo2**2)
    elif indice == 3:
        conjugado = sp.expand(termo1**2 - termo1 * termo2 + termo2**2)
        numerador = sp.expand(termo1**3 + termo2**3)
    else:
        return None
    if conjugado == 0 or _tem_raiz(numerador):
        return None
    return RacionalizacaoInfinita(
        termo1, termo2, conjugado, numerador, numerador / conjugado, indice=indice)


def racionalizar_oo_menos_oo(
    expressao: sp.Expr, ponto: sp.Expr
) -> RacionalizacaoInfinita | None:
    """∞ − ∞ com raiz e sem fração nenhuma (por isso denominador_comum não se
    aplica, como em sqrt(x²+x) − x): multiplicamos e dividimos pelo
    conjugado. Para raiz quadrada, (a + b)(a − b) = a² − b² desfaz a raiz;
    para raiz cúbica, (a + b)(a² − ab + b²) = a³ + b³ faz o mesmo. A nova
    expressão (um quociente) é algebricamente igual à original, mas numa
    forma (∞/∞, ou já sem indeterminação) que o resolvedor sabe tratar
    recursivamente. Aceita: soma de 2 termos (as duas raízes quadradas, ou
    uma raiz e um polinômio); soma de 3 ou mais termos com uma única raiz
    (os demais termos viram o "segundo termo"); e produto em que um dos
    fatores é uma dessas somas (0·∞: racionaliza só esse fator). Só para
    x -> +oo ou -oo. Devolve None se a técnica não se aplica."""
    if ponto not in (sp.oo, -sp.oo) or sp.count_ops(expressao) > 100:
        return None
    if expressao.is_Mul:
        fatores = [f for f in expressao.args if f.is_Add and _tem_raiz(f)]
        if len(fatores) != 1:
            return None
        r = _racionalizar_soma(fatores[0])
        if r is None:
            return None
        externo = sp.Mul(*[f for f in expressao.args if f is not fatores[0]])
        r.fator_original, r.externo = fatores[0], externo
        r.nova = externo * r.nova
    else:
        r = _racionalizar_soma(expressao)
        if r is None:
            return None
    if r.nova == expressao:
        return None
    return r


# ------------------------- raízes no infinito: dividir pela maior potência ----

class _SemGrau(Exception):
    pass


def _grau(e: sp.Expr) -> sp.Rational:
    """Grau assintótico de e para x -> +oo (e ~ c · x^grau), com expoentes
    racionais; levanta _SemGrau se não der para afirmar (por exemplo, se
    dois termos de mesmo grau podem se cancelar)."""
    if e.is_number:
        return sp.Rational(0)
    if e == x:
        return sp.Rational(1)
    if e.is_Add:
        graus = [_grau(t) for t in e.args]
        maior = max(graus)
        lideres = [t for t, g in zip(e.args, graus) if g == maior]
        if len(lideres) > 1:
            try:
                sinais = {sp.sign(sp.N(t.subs(x, 10**6))) for t in lideres}
            except TypeError:
                raise _SemGrau
            if len(sinais) != 1 or not sinais <= {1, -1}:
                raise _SemGrau
        return maior
    if e.is_Mul:
        return sum((_grau(f) for f in e.args), sp.Rational(0))
    if e.is_Pow and e.exp.is_Rational:
        return e.exp * _grau(e.base)
    raise _SemGrau


def _dividir_por_potencia(e: sp.Expr, k: sp.Rational) -> sp.Expr:
    """e / x^k (x > 0), com x^(grau) puxado para dentro de cada raiz:
    sqrt(x²+3x+4)/x = sqrt(1 + 3/x + 4/x²)."""
    if e.is_Add:
        return sp.Add(*[_dividir_por_potencia(t, k) for t in e.args])
    coeficiente, resto = e.as_coeff_Mul()
    expoente_x = sp.Rational(0)
    fatores = []
    for f in sp.Mul.make_args(resto):
        base, exp = f.as_base_exp()
        if base == x:
            expoente_x += exp
        elif not base.has(x):
            fatores.append(f)
        else:
            if not exp.is_Rational:
                raise _SemGrau
            d = _grau(base)
            expoente_x += d * exp
            fatores.append(_dividir_por_potencia(base, d) ** exp)
    return coeficiente * sp.Mul(*fatores) * x ** (expoente_x - k)


@dataclass
class DivisaoRadical:
    numerador: sp.Expr
    denominador: sp.Expr
    potencia: sp.Expr   # x^k, com k racional
    nova: sp.Expr       # (numerador / x^k) / (denominador / x^k), sem x^k fora das raízes


def dividir_pela_maior_potencia_com_raiz(
    expressao: sp.Expr, ponto: sp.Expr
) -> DivisaoRadical | None:
    """∞/∞ com raiz em x -> +oo: divide numerador e denominador por x^k, onde
    k é o grau (assintótico, possivelmente fracionário) do denominador. Cada
    termo vira "constante + termos que tendem a 0", e o quociente fica sem
    indeterminação. Para -oo, o resolvedor troca antes x por -x."""
    if ponto != sp.oo or not _tem_raiz(expressao) or sp.count_ops(expressao) > 100:
        return None
    numerador, denominador = sp.fraction(expressao)
    if denominador == 1 or not denominador.has(x):
        return None
    try:
        k = _grau(denominador)
        nova = _dividir_por_potencia(numerador, k) / _dividir_por_potencia(denominador, k)
    except (_SemGrau, TypeError):
        return None
    if nova == expressao:
        return None
    return DivisaoRadical(numerador, denominador, x**k, nova)


def mudar_sinal_de_x(expressao: sp.Expr, ponto: sp.Expr) -> sp.Expr | None:
    """x -> -oo com raiz: f(x) = g(-x), e -x -> +oo. Devolve g(x) = f(-x)."""
    if ponto != -sp.oo or not _tem_raiz(expressao):
        return None
    return expressao.subs(x, -x)


# --------------------- várias raízes: somar e subtrair o termo dominante ------

@dataclass
class SeparacaoRaizes:
    pecas: list    # (termo original, parte linear c·a·x, parcela termo - parte linear)
    resto: sp.Expr  # polinômio que sobra: demais termos + somas das partes lineares


def separar_raizes(expressao: sp.Expr, ponto: sp.Expr) -> SeparacaoRaizes | None:
    """∞ − ∞ com duas ou mais raízes (c · P^(1/n), com P de grau n e
    coeficiente líder a^n): cada raiz se comporta como c·a·x. Somando e
    subtraindo essa parte linear, a expressão vira uma soma de parcelas
    (raiz − c·a·x), cada uma um ∞ − ∞ simples, mais um polinômio. Só para
    x -> +oo."""
    if ponto != sp.oo or not expressao.is_Add or sp.count_ops(expressao) > 100:
        return None
    pecas, resto = [], sp.Integer(0)
    for termo in expressao.args:
        if not _tem_raiz(termo):
            if not termo.is_polynomial(x):
                return None
            resto += termo
            continue
        indice = _indice_da_raiz(termo)
        if indice is None:
            return None
        coeficiente, raiz = termo.as_coeff_Mul()
        base = sp.Poly(raiz.base, x)
        if base.degree() != indice or not base.LC().is_positive:
            return None
        a = base.LC() ** sp.Rational(1, indice)
        if not a.is_Rational:
            return None
        linear = coeficiente * a * x
        pecas.append((termo, linear, termo - linear))
        resto += linear
    if len(pecas) < 2:
        return None
    return SeparacaoRaizes(pecas, sp.expand(resto))


@dataclass
class ProdutoComoQuociente:
    fator_zero: sp.Expr      # fator cujo limite é 0
    fator_infinito: sp.Expr  # fator cujo limite é oo ou -oo
    nova: sp.Expr            # fator_zero / (1/fator_infinito), sem auto-simplificar


def produto_como_quociente(
    expressao: sp.Expr, ponto: sp.Expr
) -> ProdutoComoQuociente | None:
    """0 · ∞: reescreve o produto fator_zero · fator_infinito como o quociente
    fator_zero / (1/fator_infinito). Como 1/fator_infinito -> 0 (pois
    fator_infinito -> ±∞), a nova expressão fica na forma 0/0 — o mesmo
    valor da original, mas em uma estrutura de fração que o resolvedor já
    sabe tratar recursivamente (fatoração, racionalização, limites
    fundamentais ou L'Hôpital). Só para produto de exatamente 2 fatores
    (`expressao.is_Mul` com `len(expressao.args) == 2`); produtos de 3 ou
    mais fatores ficam fora de escopo. Devolve None se a técnica não se
    aplica."""
    if not expressao.is_Mul or len(expressao.args) != 2:
        return None
    if sp.count_ops(expressao) > 100:
        return None
    fator1, fator2 = expressao.args
    lados = lados_definidos(expressao, ponto) if ponto.is_finite else [None]
    if not lados:
        return None
    papel = None  # (fator_zero, fator_infinito), precisa ser o mesmo em todo lado
    for lado in lados:
        limite1 = limite_da_parte(fator1, ponto, lado)
        limite2 = limite_da_parte(fator2, ponto, lado)
        if limite1 is None or limite2 is None:
            return None
        if limite1 == 0 and limite2 in (sp.oo, -sp.oo):
            papel_lado = (fator1, fator2)
        elif limite2 == 0 and limite1 in (sp.oo, -sp.oo):
            papel_lado = (fator2, fator1)
        else:
            return None
        if papel is None:
            papel = papel_lado
        elif papel != papel_lado:
            return None
    fator_zero, fator_infinito = papel

    # Duas camadas de evaluate=False: sem isso o SymPy desfaz a divisão de
    # volta para fator_zero * fator_infinito (perdendo a estrutura de fração).
    inverso = 1 / fator_infinito
    denominador = sp.Pow(inverso, -1, evaluate=False)
    nova = sp.Mul(fator_zero, denominador, evaluate=False)
    if nova == expressao:
        return None
    numerador_nova, denominador_nova = sp.fraction(nova)
    if numerador_nova != fator_zero or denominador_nova == 1:
        return None
    return ProdutoComoQuociente(fator_zero, fator_infinito, nova)


@dataclass
class PotenciaExponencial:
    base: sp.Expr          # f(x)
    expoente: sp.Expr      # g(x)
    log_base: sp.Expr      # ln(f(x))
    coeficiente: sp.Expr   # constante numérica multiplicando o expoente (1, se não houver)
    resto: sp.Expr         # expoente / coeficiente (o que de fato multiplica log_base em `nova`)
    nova: sp.Expr          # resto * log_base: o novo limite a calcular (0 · ∞)


def potencia_para_exponencial(
    expressao: sp.Expr, ponto: sp.Expr
) -> PotenciaExponencial | None:
    """1^∞, 0^0 ou ∞^0: reescreve f(x)^g(x) usando a identidade
    f^g = e^(g · ln f), válida onde f(x) é positiva (o chamador já garantiu a
    forma via identificar_forma, então não reconferimos os limites de base e
    expoente aqui). Separamos do expoente uma eventual constante numérica
    multiplicativa (ex.: em 2x, a constante é 2) para que `nova` continue
    sendo um produto de só 2 fatores (resto · ln f) — se deixássemos o
    expoente inteiro, o SymPy "espalharia" a constante no produto, e a
    técnica de 0 · ∞ (que só reconhece 2 fatores) não se aplicaria depois. O
    resolvedor multiplica o resultado desse limite por `coeficiente` antes de
    aplicar a exponencial. `nova` sempre cai numa forma 0 · ∞ (resolvida pelo
    resolvedor de forma recursiva). Devolve None se a expressão não é uma
    potência ou é grande demais."""
    if not expressao.is_Pow or sp.count_ops(expressao) > 100:
        return None
    base, expoente = expressao.base, expressao.exp
    log_base = sp.log(base)
    coeficiente, resto = expoente.as_coeff_Mul()
    nova = resto * log_base
    return PotenciaExponencial(base, expoente, log_base, coeficiente, resto, nova)


@dataclass
class LHopital:
    numerador: sp.Expr              # numerador original
    denominador: sp.Expr            # denominador original
    derivada_numerador: sp.Expr     # d/dx do numerador
    derivada_denominador: sp.Expr   # d/dx do denominador
    nova: sp.Expr                   # derivada_numerador / derivada_denominador


def aplicar_lhopital(expressao: sp.Expr, ponto: sp.Expr) -> LHopital | None:
    """Regra de L'Hôpital: em 0/0 ou ∞/∞, o limite do quociente é igual ao
    limite do quociente das derivadas (quando este existe). Deriva numerador
    e denominador separadamente (nunca a fração inteira, que acionaria a
    regra do quociente e faria a expressão crescer a cada aplicação).
    Devolve None se não há fração explícita, se a expressão é grande demais,
    ou se derivar não mudou nada (evita reaplicar a técnica sem progresso)."""
    if sp.count_ops(expressao) > 100:
        return None
    numerador, denominador = sp.fraction(expressao)
    if denominador == 1:
        return None
    derivada_num = sp.diff(numerador, x)
    derivada_den = sp.diff(denominador, x)
    if derivada_den == 0:
        return None
    if derivada_num == numerador and derivada_den == denominador:
        return None
    nova = derivada_num / derivada_den
    if nova == expressao:
        return None
    return LHopital(numerador, denominador, derivada_num, derivada_den, nova)


@dataclass
class Bloco:
    lado: str                   # "numerador" ou "denominador"
    nome: str                   # nome curto para a explicação
    u: sp.Expr                  # argumento que tende a 0
    g: sp.Expr                  # o fator reconhecido, ex.: sen(3x)
    h: sp.Expr                  # com o que ele se compara, ex.: 3x (ou u²)
    valor: sp.Expr              # limite de g/h quando u -> 0
    formula: str                # o limite fundamental em LaTeX


@dataclass
class Fundamentais:
    numerador: sp.Expr
    denominador: sp.Expr
    blocos: list[Bloco]
    fator: sp.Expr              # produto dos limites fundamentais (valor1 / valor2)
    resto: sp.Expr              # o que sobra para calcular
    valor_denominador: sp.Expr | None = None  # valor do bloco do denominador


def _bloco_de(fator: sp.Expr, lado: str) -> Bloco | None:
    """Reconhece um dos limites fundamentais em um fator, ou None."""
    if fator.func in (sp.sin, sp.tan):
        u = fator.args[0]
        nome = "sen" if fator.func == sp.sin else "tg"
        letra = r"\sin" if fator.func == sp.sin else r"\tan"
        return Bloco(lado, nome, u, fator, u, sp.Integer(1),
                     rf"\lim_{{u \to 0}} \frac{{{letra} u}}{{u}} = 1")
    if fator.is_Pow and fator.exp == 2 and fator.base.func == sp.sin:
        u = fator.base.args[0]
        return Bloco(lado, "sen²", u, fator, u**2, sp.Integer(1),
                     r"\lim_{u \to 0} \frac{\sin^{2} u}{u^{2}} = 1")
    if fator.func == sp.log:
        u = fator.args[0] - 1
        return Bloco(lado, "ln(1+u)", u, fator, u, sp.Integer(1),
                     r"\lim_{u \to 0} \frac{\ln(1 + u)}{u} = 1")
    if fator.is_Add and len(fator.args) == 2:
        if sp.Integer(-1) in fator.args:
            outro = [a for a in fator.args if a != -1][0]
            if outro.func == sp.exp:
                u = outro.args[0]
                return Bloco(lado, "e^u-1", u, fator, u, sp.Integer(1),
                             r"\lim_{u \to 0} \frac{e^{u} - 1}{u} = 1")
            if (outro.is_Pow and outro.base.is_number and outro.base.is_positive
                    and outro.base != 1 and outro.exp.has(x)):
                u = outro.exp
                return Bloco(lado, "a^u-1", u, fator, u, sp.log(outro.base),
                             rf"\lim_{{u \to 0}} \frac{{{sp.latex(outro.base)}^{{u}} - 1}}{{u}}"
                             rf" = {sp.latex(sp.log(outro.base), ln_notation=True)}")
        if sp.Integer(-1) in fator.args:
            outro = [a for a in fator.args if a != -1][0]
            if outro.func == sp.cos:
                u = outro.args[0]
                return Bloco(lado, "cos-1", u, fator, u**2, -sp.Rational(1, 2),
                             r"\lim_{u \to 0} \frac{\cos u - 1}{u^{2}} = -\frac{1}{2}")
        if sp.Integer(1) in fator.args:
            outro = [a for a in fator.args if a != 1][0]
            if outro.is_Mul and len(outro.args) == 2 and outro.args[0] == -1 \
                    and outro.args[1].func == sp.cos:
                u = outro.args[1].args[0]
                return Bloco(lado, "1-cos", u, fator, u**2, sp.Rational(1, 2),
                             r"\lim_{u \to 0} \frac{1 - \cos u}{u^{2}} = \frac{1}{2}")
    return None


def _acha_bloco(parte: sp.Expr, lado: str, ponto: sp.Expr, lados: list):
    """Procura em `parte` (um produto) um fator fundamental com u -> 0 em todos
    os `lados` onde a função existe. Devolve (bloco, demais fatores) ou
    (None, parte)."""
    fatores = list(sp.Mul.make_args(parte))
    for i, fator in enumerate(fatores):
        bloco = _bloco_de(fator, lado)
        if bloco is None or not bloco.u.has(x):
            continue
        if all(limite_da_parte(bloco.u, ponto, l) == 0 for l in lados):
            return bloco, sp.Mul(*(fatores[:i] + fatores[i + 1:]))
    return None, parte


def aplicar_limites_fundamentais(
    expressao: sp.Expr, ponto: sp.Expr
) -> Fundamentais | None:
    """Reconhece sen u/u, tg u/u, (e^u-1)/u, ln(1+u)/u, (1-cos u)/u², sen²u/u²
    e (a^u-1)/u com u -> 0, no numerador e/ou no denominador. Reescreve
    N/D = [g1/h1 ÷ g2/h2] · [h1·resto1 / (h2·resto2)] e devolve o fator
    fundamental e o resto, que o resolvedor calcula em seguida. u precisa
    tender a 0 por todos os lados em que a função existe."""
    if sp.count_ops(expressao) > 100:
        return None
    numerador, denominador = sp.fraction(expressao)
    if denominador == 1:
        return None
    lados = lados_definidos(expressao, ponto) if ponto.is_finite else [None]
    if not lados:
        return None
    bloco_n, resto_n = _acha_bloco(numerador, "numerador", ponto, lados)
    bloco_d, resto_d = _acha_bloco(denominador, "denominador", ponto, lados)
    if bloco_n is None and bloco_d is None:
        return None
    um = sp.Integer(1)
    h_n, v_n = (bloco_n.h, bloco_n.valor) if bloco_n else (um, um)
    h_d, v_d = (bloco_d.h, bloco_d.valor) if bloco_d else (um, um)
    resto = h_n * resto_n / (h_d * resto_d)
    if not resto.atoms(sp.Function):
        resto = sp.cancel(sp.together(resto))  # com funções, o cancel desfaria os fatores
    if resto == expressao or resto.has(sp.nan, sp.zoo, sp.oo):
        return None
    blocos = [b for b in (bloco_n, bloco_d) if b is not None]
    fator = sp.expand_log(v_n / v_d, force=True)
    return Fundamentais(numerador, denominador, blocos, fator, resto,
                        v_d if bloco_d else None)
