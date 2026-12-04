"""pdfium を同じプロセスの中で呼ぶときの 1 本のロック。

pypdfium2 の公式の説明: PDFium はスレッド安全ではなく、別の文書でも複数のスレッドから同時に呼んではならない
（https://github.com/pypdfium2-team/pypdfium2 の README「Thread safety」）。破ると Segfault でサーバーごと落ちる。
プロセス内で pdfium を触る所（文書を開く・ページを描く・物体を読む・閉じる）は必ずこのロックの中で行う。
描画の別プロセス（pdf_tables.render_region_async）は各プロセスが自前の pdfium とロックを持つので、並列の速さは落ちない。
RLock なので同じスレッドの入れ子は通る。"""
from __future__ import annotations

import threading

PDFIUM_LOCK = threading.RLock()
