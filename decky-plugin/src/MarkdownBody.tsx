import React from "react";
import { marked, type Token, type Tokens } from "marked";

function isSafeHref(href: string | null | undefined): href is string {
  if (!href) return false;
  return href.startsWith("https://") || href.startsWith("http://");
}

function renderInline(tokens: Token[] | undefined, keyPrefix: string): React.ReactNode {
  if (!tokens || tokens.length === 0) return null;

  return tokens.map((token, i) => {
    const key = `${keyPrefix}-${i}`;
    switch (token.type) {
      case "strong":
        return <strong key={key}>{renderInline((token as Tokens.Strong).tokens, key)}</strong>;
      case "em":
        return <em key={key}>{renderInline((token as Tokens.Em).tokens, key)}</em>;
      case "del":
        return <del key={key}>{renderInline((token as Tokens.Del).tokens, key)}</del>;
      case "codespan":
        return (
          <code
            key={key}
            style={{
              backgroundColor: "rgba(255, 255, 255, 0.1)",
              borderRadius: 3,
              padding: "1px 4px",
              fontSize: "0.9em",
              fontFamily: "monospace",
            }}
          >
            {(token as Tokens.Codespan).text}
          </code>
        );
      case "br":
        return <br key={key} />;
      case "checkbox":
        return null;
      case "escape":
        return <React.Fragment key={key}>{(token as Tokens.Escape).text}</React.Fragment>;
      case "link": {
        const link = token as Tokens.Link;
        const label = link.tokens?.length ? renderInline(link.tokens, key) : link.text;
        if (!isSafeHref(link.href)) {
          return <span key={key}>{label}</span>;
        }
        return (
          <a
            key={key}
            href={link.href}
            target="_blank"
            rel="noreferrer"
            title={link.title ?? link.href}
            style={{
              color: "#60a5fa",
              textDecoration: "underline",
              wordBreak: "break-word",
            }}
          >
            {label}
          </a>
        );
      }
      case "image": {
        const img = token as Tokens.Image;
        const alt = img.text || img.title || "image";
        return (
          <span key={key} style={{ opacity: 0.8, fontStyle: "italic" }}>
            [{alt}]
          </span>
        );
      }
      case "text": {
        const textToken = token as Tokens.Text;
        if (textToken.tokens && textToken.tokens.length > 0) {
          return <React.Fragment key={key}>{renderInline(textToken.tokens, key)}</React.Fragment>;
        }
        return <React.Fragment key={key}>{textToken.text}</React.Fragment>;
      }
      default:
        return <React.Fragment key={key}>{"text" in token && typeof token.text === "string" ? token.text : token.raw}</React.Fragment>;
    }
  });
}

function headingStyle(depth: number): React.CSSProperties {
  const sizes: Record<number, number> = {
    1: 17,
    2: 15,
    3: 14,
    4: 13,
    5: 12.5,
    6: 12,
  };
  return {
    fontSize: sizes[depth] ?? 13,
    fontWeight: depth <= 2 ? 700 : 600,
    margin: depth === 1 ? "4px 0 8px" : "12px 0 6px",
    lineHeight: 1.3,
    borderBottom: depth <= 2 ? "1px solid rgba(255, 255, 255, 0.14)" : undefined,
    paddingBottom: depth <= 2 ? 3 : undefined,
    opacity: depth === 6 ? 0.85 : 1,
  };
}

function renderHeading(token: Tokens.Heading, key: string): React.ReactNode {
  const style = headingStyle(token.depth);
  const children = renderInline(token.tokens, key);
  switch (token.depth) {
    case 1:
      return <h1 key={key} style={style}>{children}</h1>;
    case 2:
      return <h2 key={key} style={style}>{children}</h2>;
    case 3:
      return <h3 key={key} style={style}>{children}</h3>;
    case 4:
      return <h4 key={key} style={style}>{children}</h4>;
    case 5:
      return <h5 key={key} style={style}>{children}</h5>;
    default:
      return <h6 key={key} style={style}>{children}</h6>;
  }
}

function renderListItem(item: Tokens.ListItem, key: string): React.ReactNode {
  const isTask = Boolean(item.task);
  return (
    <li
      key={key}
      style={{
        marginBottom: 4,
        listStyleType: isTask ? "none" : undefined,
        marginLeft: isTask ? -18 : undefined,
      }}
    >
      {isTask && (
        <input
          type="checkbox"
          checked={Boolean(item.checked)}
          disabled
          readOnly
          style={{ marginRight: 6, verticalAlign: "middle" }}
        />
      )}
      {item.tokens.map((child, idx) => {
        const childKey = `${key}-t-${idx}`;
        if (child.type === "text") {
          const textChild = child as Tokens.Text;
          return (
            <React.Fragment key={childKey}>
              {textChild.tokens ? renderInline(textChild.tokens, childKey) : textChild.text}
            </React.Fragment>
          );
        }
        return renderBlock(child, childKey);
      })}
    </li>
  );
}

function renderBlock(token: Token, key: string): React.ReactNode {
  switch (token.type) {
    case "heading":
      return renderHeading(token as Tokens.Heading, key);
    case "paragraph":
      return (
        <p key={key} style={{ margin: "0 0 8px" }}>
          {renderInline((token as Tokens.Paragraph).tokens, key)}
        </p>
      );
    case "list": {
      const list = token as Tokens.List;
      const items = list.items.map((item, idx) => renderListItem(item, `${key}-i-${idx}`));
      const style: React.CSSProperties = {
        margin: "4px 0 8px",
        paddingLeft: 20,
      };
      if (list.ordered) {
        const start = typeof list.start === "number" ? list.start : undefined;
        return (
          <ol key={key} start={start} style={style}>
            {items}
          </ol>
        );
      }
      return (
        <ul key={key} style={style}>
          {items}
        </ul>
      );
    }
    case "code": {
      const code = token as Tokens.Code;
      return (
        <div
          key={key}
          style={{
            margin: "6px 0 10px",
            backgroundColor: "rgba(0, 0, 0, 0.35)",
            border: "1px solid rgba(255, 255, 255, 0.12)",
            borderRadius: 4,
            overflow: "hidden",
          }}
        >
          {code.lang && (
            <div
              style={{
                fontSize: 10,
                textTransform: "uppercase",
                letterSpacing: "0.04em",
                opacity: 0.7,
                padding: "3px 8px",
                borderBottom: "1px solid rgba(255, 255, 255, 0.1)",
                backgroundColor: "rgba(255, 255, 255, 0.04)",
              }}
            >
              {code.lang}
            </div>
          )}
          <pre
            style={{
              margin: 0,
              padding: "8px 10px",
              overflowX: "auto",
              fontSize: 12,
              lineHeight: 1.4,
              fontFamily: "monospace",
            }}
          >
            <code>{code.text}</code>
          </pre>
        </div>
      );
    }
    case "blockquote": {
      const quote = token as Tokens.Blockquote;
      return (
        <blockquote
          key={key}
          style={{
            margin: "6px 0 10px",
            padding: "4px 0 4px 10px",
            borderLeft: "3px solid rgba(96, 165, 250, 0.6)",
            opacity: 0.9,
          }}
        >
          {quote.tokens.map((child, idx) => renderBlock(child, `${key}-q-${idx}`))}
        </blockquote>
      );
    }
    case "table": {
      const table = token as Tokens.Table;
      const cellAlign = (colIdx: number): React.CSSProperties["textAlign"] => {
        const a = table.align[colIdx];
        if (a === "center" || a === "right" || a === "left") return a;
        return "left";
      };
      return (
        <div
          key={key}
          style={{
            margin: "6px 0 10px",
            overflowX: "auto",
            border: "1px solid rgba(255, 255, 255, 0.14)",
            borderRadius: 4,
          }}
        >
          <table
            style={{
              width: "100%",
              borderCollapse: "collapse",
              fontSize: 12,
            }}
          >
            <thead>
              <tr style={{ backgroundColor: "rgba(255, 255, 255, 0.08)" }}>
                {table.header.map((cell, colIdx) => (
                  <th
                    key={`${key}-h-${colIdx}`}
                    style={{
                      textAlign: cellAlign(colIdx),
                      padding: "5px 8px",
                      fontWeight: 600,
                      borderBottom: "1px solid rgba(255, 255, 255, 0.16)",
                      borderRight:
                        colIdx < table.header.length - 1
                          ? "1px solid rgba(255, 255, 255, 0.08)"
                          : undefined,
                    }}
                  >
                    {renderInline(cell.tokens, `${key}-h-${colIdx}`)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {table.rows.map((row, rowIdx) => (
                <tr
                  key={`${key}-r-${rowIdx}`}
                  style={{
                    backgroundColor:
                      rowIdx % 2 === 1 ? "rgba(255, 255, 255, 0.03)" : undefined,
                  }}
                >
                  {row.map((cell, colIdx) => (
                    <td
                      key={`${key}-r-${rowIdx}-c-${colIdx}`}
                      style={{
                        textAlign: cellAlign(colIdx),
                        padding: "5px 8px",
                        borderTop:
                          rowIdx > 0 ? "1px solid rgba(255, 255, 255, 0.08)" : undefined,
                        borderRight:
                          colIdx < row.length - 1
                            ? "1px solid rgba(255, 255, 255, 0.08)"
                            : undefined,
                      }}
                    >
                      {renderInline(cell.tokens, `${key}-r-${rowIdx}-c-${colIdx}`)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
    }
    case "hr":
      return (
        <hr
          key={key}
          style={{
            border: "none",
            borderTop: "1px solid rgba(255, 255, 255, 0.18)",
            margin: "10px 0",
          }}
        />
      );
    case "space":
      return null;
    case "html":
      return (
        <pre
          key={key}
          style={{
            margin: "4px 0 8px",
            whiteSpace: "pre-wrap",
            fontSize: 12,
            opacity: 0.85,
            fontFamily: "inherit",
          }}
        >
          {token.raw}
        </pre>
      );
    case "text": {
      const textToken = token as Tokens.Text;
      return (
        <p key={key} style={{ margin: "0 0 6px" }}>
          {textToken.tokens ? renderInline(textToken.tokens, key) : textToken.raw}
        </p>
      );
    }
    default:
      return null;
  }
}

export function MarkdownBody({ text }: { text: string }) {
  const tokens = marked.lexer(text.replace(/\r\n/g, "\n"), {
    gfm: true,
    breaks: false,
  });

  return (
    <div
      style={{
        maxHeight: 360,
        overflowY: "auto",
        fontSize: 13,
        lineHeight: 1.45,
        textAlign: "left",
        paddingRight: 4,
      }}
    >
      {tokens.map((token, idx) => renderBlock(token, `b-${idx}`))}
    </div>
  );
}
