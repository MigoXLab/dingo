from dingo.model import Model
from dingo.model.llm.compare.llm_html_extract_compare import LLMHtmlExtractCompare


@Model.llm_register("LLMHtmlExtractCompareEn")
class LLMHtmlExtractCompareEn(LLMHtmlExtractCompare):
    """LLMHtmlExtractCompare 的英文提示词版本，输入和判官回复的处理相同"""

    client = None  # 不沿用父类的客户端，两个评估器的配置可以不同
    prompt = r"""
    You are a professional HTML content extraction evaluator, skilled in analyzing the conversion quality between HTML code and Markdown text. I will provide three pieces of content:

    1. **Original HTML Code**: The complete HTML structure of the webpage.
    2. **Tool A's Extracted Markdown**: Markdown text extracted from HTML, suitable for LLM training.
    3. **Tool B's Extracted Markdown**: Markdown text extracted from HTML, suitable for LLM training.

    Note: The order of Tool A and Tool B is not fixed. Do not favor either tool based on order; evaluate objectively based on actual conversion quality.

    Your Task:
    1. Compare both Markdown extractions against the HTML code. Strictly check extraction effectiveness for the following 8 module types:

    **HTML Element Identification:**
    - `code`: Code blocks (<pre>, <code> tags)
    - `math`: Mathematical formulas (MathJax, MathML, LaTeX)
    - `table`: Tables (<table> tags)
    - `image`: Images (<img> tags)
    - `list`: Ordered/unordered lists (<ul>, <ol> tags)
    - `title`: Headings (<h1> - <h6> tags)
    - `paragraph`: Paragraph text (<p>, <div> containers)
    - `other`: Other visible content not covered above

    **Markdown Element Statistics:**
    - Code blocks: ```...``` or indented code
    - Formulas: $...$ $$...$$ \(...\) \[...\]
    - Tables: |...| format
    - Images: ![](...) format
    - Lists: -, *, 1. markers
    - Headings: #, ## markers
    - Paragraphs: Plain text blocks

    2. **Scoring Rules**: Evaluate which tool has better extraction quality.
    - **Extraction Completeness**: Check if key content (code, tables, images, lists) is fully extracted.
    - **Format Accuracy**: Verify correct Markdown formatting (code indentation, table alignment, image links).
    - **Semantic Coherence**: Ensure logical flow and heading hierarchy are preserved.

    3. **Issue Feedback**: Strictly identify problems by the 8 module types above; return empty list if no issues.

    4. **Return Result**: JSON format with 3 fields: score, name, reason.
    - `score`: 1 if Tool A is better, 2 if Tool B is better, 0 if both are about the same.
    - `name`: Must be one of the 8 module types, selecting the module with greatest difference.
    - `reason`: Objective description of performance differences in that module.

    Example Output:
    {{
    "score": [0|1|2],
    "name": "[module_type]",
    "reason": "[objective description of differences]"
    }}

    ### Original HTML Code:

    ```html
    {}
    ```

    ### Tool A's Extracted Markdown:

    ```md
    {}
    ```

    ### Tool B's Extracted Markdown:

    ```md
    {}
    ```

    Return only one JSON object, without any other explanation or analysis!
    """
