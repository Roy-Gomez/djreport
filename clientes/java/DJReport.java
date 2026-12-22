import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.stream.Collectors;

/**
 * Cliente de DJreport para Java 11+, sin dependencias. Necesita el estudio abierto
 * en el mismo equipo ({@code djreport start}); usa el fuente.json de la plantilla.
 *
 * <pre>
 * byte[] pdf = new DJReport().generar("guia-remision", Map.of("ID_GUIA", 804));
 * </pre>
 *
 * Como programa: {@code java DJReport.java guia-remision salida.pdf ID_GUIA=804}
 * Otro puerto: variable de entorno {@code DJREPORT_URL}.
 */
public class DJReport {
    private final String url;
    private final HttpClient http = HttpClient.newHttpClient();

    public DJReport() {
        this(System.getenv().getOrDefault("DJREPORT_URL", "http://localhost:5489"));
    }

    public DJReport(String url) {
        this.url = url;
    }

    /** Genera el documento; {@code parametros} reemplaza los guardados en la plantilla. */
    public byte[] generar(String plantilla, Map<String, ?> parametros) throws IOException, InterruptedException {
        return generar(plantilla, parametros, "pdf");
    }

    /** Igual, en el formato pedido: {@code "pdf"}, {@code "docx"} (Word) o {@code "xlsx"} (Excel). */
    public byte[] generar(String plantilla, Map<String, ?> parametros, String formato)
            throws IOException, InterruptedException {
        String valores = parametros.entrySet().stream()
                .map(e -> texto(e.getKey()) + ":" + texto(String.valueOf(e.getValue())))
                .collect(Collectors.joining(",", "{", "}"));
        String cuerpo = "{\"codigo\":" + texto(plantilla) + ",\"parametros\":" + valores + ",\"formato\":" + texto(formato) + "}";
        HttpRequest peticion = HttpRequest.newBuilder(URI.create(url + "/api/ejecutar"))
                .header("Content-Type", "application/json")
                .header("X-Estudio-Documentos", "1")
                .POST(HttpRequest.BodyPublishers.ofString(cuerpo, StandardCharsets.UTF_8))
                .build();
        HttpResponse<byte[]> respuesta = http.send(peticion, HttpResponse.BodyHandlers.ofByteArray());
        if (respuesta.statusCode() != 200) {
            throw new IOException("DJreport " + respuesta.statusCode() + ": "
                    + new String(respuesta.body(), StandardCharsets.UTF_8));
        }
        return respuesta.body();
    }

    private static String texto(String valor) {
        StringBuilder json = new StringBuilder("\"");
        for (char c : valor.toCharArray()) {
            if (c == '"' || c == '\\') {
                json.append('\\').append(c);
            } else if (c < 32) {
                json.append(String.format("\\u%04x", (int) c));
            } else {
                json.append(c);
            }
        }
        return json.append('"').toString();
    }

    public static void main(String[] args) throws Exception {
        if (args.length < 2) {
            System.err.println("Uso: java DJReport.java <plantilla> <salida> [NOMBRE=VALOR ...]");
            System.exit(1);
        }
        Map<String, String> parametros = new LinkedHashMap<>();
        for (int i = 2; i < args.length; i++) {
            String[] par = args[i].split("=", 2);
            if (par.length != 2) {
                throw new IllegalArgumentException("Escribe cada parámetro como NOMBRE=VALOR: " + args[i]);
            }
            parametros.put(par[0], par[1]);
        }
        String formato = args[1].substring(args[1].lastIndexOf('.') + 1).toLowerCase();
        Files.write(Path.of(args[1]), new DJReport().generar(args[0], parametros, formato));
        System.out.println(args[1]);
    }
}
