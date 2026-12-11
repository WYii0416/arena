"""极简 JS 对象字面量解析器。

ggez.gg 把数据以 SvelteKit 的 JS 字面量形式内嵌在页面里，
键名不带引号（如 {type:"data",data:{rows:[...]}}），不是合法 JSON。
这里实现一个递归下降解析器把它转成 Python 对象。
"""


class JSLiteralError(ValueError):
    pass


class Parser:
    def __init__(self, text):
        self.s = text
        self.i = 0
        self.n = len(text)

    def ws(self):
        while self.i < self.n and self.s[self.i] in " \t\r\n":
            self.i += 1

    def peek(self):
        return self.s[self.i] if self.i < self.n else ""

    def expect(self, ch):
        self.ws()
        if self.peek() != ch:
            raise JSLiteralError(f"位置 {self.i} 期望 {ch!r} 实际 {self.peek()!r}")
        self.i += 1

    def parse(self):
        self.ws()
        v = self.value()
        return v

    def value(self):
        self.ws()
        c = self.peek()
        if c == "{":
            return self.obj()
        if c == "[":
            return self.arr()
        if c in "\"'":
            return self.string()
        if c == "`":
            return self.template()
        # 标识符或字面量
        start = self.i
        while self.i < self.n and (self.s[self.i].isalnum()
                                   or self.s[self.i] in "_$.-+"):
            self.i += 1
        tok = self.s[start:self.i]
        if not tok:
            raise JSLiteralError(f"位置 {self.i} 无法解析")
        if tok == "true":
            return True
        if tok == "false":
            return False
        if tok in ("null", "undefined", "void 0"):
            return None
        if tok == "NaN":
            return None
        if tok == "Infinity":
            return None
        try:
            return int(tok)
        except ValueError:
            pass
        try:
            return float(tok)
        except ValueError:
            pass
        # 形如 -1 的负数已被上面字符集覆盖；其余按标识符返回
        return tok

    def obj(self):
        self.expect("{")
        out = {}
        self.ws()
        if self.peek() == "}":
            self.i += 1
            return out
        while True:
            self.ws()
            # 键：标识符 / 字符串 / 数字
            if self.peek() in "\"'":
                key = self.string()
            else:
                start = self.i
                while self.i < self.n and (self.s[self.i].isalnum()
                                           or self.s[self.i] in "_$."):
                    self.i += 1
                key = self.s[start:self.i]
            self.ws()
            self.expect(":")
            out[key] = self.value()
            self.ws()
            c = self.peek()
            if c == ",":
                self.i += 1
                self.ws()
                if self.peek() == "}":
                    self.i += 1
                    return out
                continue
            if c == "}":
                self.i += 1
                return out
            raise JSLiteralError(f"位置 {self.i} 对象结构异常 {c!r}")

    def arr(self):
        self.expect("[")
        out = []
        self.ws()
        if self.peek() == "]":
            self.i += 1
            return out
        while True:
            out.append(self.value())
            self.ws()
            c = self.peek()
            if c == ",":
                self.i += 1
                self.ws()
                if self.peek() == "]":
                    self.i += 1
                    return out
                continue
            if c == "]":
                self.i += 1
                return out
            raise JSLiteralError(f"位置 {self.i} 数组结构异常 {c!r}")

    def string(self):
        quote = self.peek()
        self.i += 1
        buf = []
        while self.i < self.n:
            c = self.s[self.i]
            if c == "\\":
                self.i += 1
                if self.i >= self.n:
                    break
                e = self.s[self.i]
                buf.append({"n": "\n", "t": "\t", "r": "\r", "b": "\b",
                            "f": "\f", "0": "\0"}.get(e, e))
                self.i += 1
                continue
            if c == quote:
                self.i += 1
                return "".join(buf)
            buf.append(c)
            self.i += 1
        raise JSLiteralError("字符串未闭合")

    def template(self):
        """反引号模板字符串，无插值时按普通字符串处理。"""
        self.i += 1
        buf = []
        while self.i < self.n:
            c = self.s[self.i]
            if c == "\\":
                self.i += 1
                buf.append(self.s[self.i] if self.i < self.n else "")
                self.i += 1
                continue
            if c == "`":
                self.i += 1
                return "".join(buf)
            if c == "$" and self.i + 1 < self.n and self.s[self.i + 1] == "{":
                # 跳过插值表达式
                depth, self.i = 1, self.i + 2
                while self.i < self.n and depth:
                    if self.s[self.i] == "{":
                        depth += 1
                    elif self.s[self.i] == "}":
                        depth -= 1
                    self.i += 1
                continue
            buf.append(c)
            self.i += 1
        raise JSLiteralError("模板字符串未闭合")


def loads(text):
    """解析 JS 对象字面量。"""
    return Parser(text).parse()
