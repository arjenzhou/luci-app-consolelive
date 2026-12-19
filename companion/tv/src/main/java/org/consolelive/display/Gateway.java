package org.consolelive.display;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.Proxy;
import java.net.Socket;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import java.util.Locale;
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLException;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.X509TrustManager;
import org.json.JSONObject;

/** One private IPv4 gateway. Probe collects the leaf, never sends an application request. */
final class Gateway {
    static final int TIMEOUT = 3200;
    final String address;
    final int port;
    final String local;
    private final byte[] expected;

    static final class Endpoint {
        final String address;
        final int port;

        Endpoint(String value) {
            if (value == null || !value.matches("[0-9.]{7,15}(:[1-9][0-9]{0,4})?"))
                throw new IllegalArgumentException();
            String[] parts = value.split(":");
            address = parts[0];
            port = parts.length == 2 ? Integer.parseInt(parts[1]) : 443;
            if (port > 65535) throw new IllegalArgumentException();
            String[] nums = address.split("\\.", -1);
            if (nums.length != 4) throw new IllegalArgumentException();
            int[] oct = new int[4];
            for (int i = 0; i < 4; i++) {
                if (!nums[i].matches("0|[1-9][0-9]{0,2}") || (oct[i] = Integer.parseInt(nums[i])) > 255)
                    throw new IllegalArgumentException();
            }
            if (!(oct[0] == 10 || (oct[0] == 192 && oct[1] == 168)
                    || (oct[0] == 172 && oct[1] >= 16 && oct[1] <= 31)))
                throw new IllegalArgumentException();
        }
    }

    Gateway(Endpoint target, String local, byte[] pin) {
        if (pin == null || pin.length != 32) throw new IllegalArgumentException();
        this.address = target.address;
        this.port = target.port;
        this.local = local;
        this.expected = pin.clone();
    }

    static String displayHash(byte[] hash) {
        if (hash == null || hash.length != 32) throw new IllegalArgumentException();
        StringBuilder text = new StringBuilder();
        for (int i=0; i<16; i++) {
            if (i > 0 && i%2 == 0) text.append(i==8 ? "\n" : " ");
            text.append(String.format(Locale.ROOT,"%02X",hash[i] & 255));
        }
        return text.toString();
    }

    String fingerprint() { return displayHash(expected); }

    static byte[] hash(X509Certificate cert) throws CertificateException {
        try {
            cert.checkValidity();
            return MessageDigest.getInstance("SHA-256").digest(cert.getEncoded());
        } catch (GeneralSecurityException ex) {
            throw new CertificateException();
        }
    }

    static final class Leaf implements X509TrustManager {
        private final byte[] expected;
        private byte[] observed;

        Leaf(byte[] expected) { this.expected = expected; }
        @Override public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
        @Override public void checkClientTrusted(X509Certificate[] chain,String type) throws CertificateException {
            throw new CertificateException();
        }
        @Override public void checkServerTrusted(X509Certificate[] chain,String type) throws CertificateException {
            if (chain == null || chain.length == 0) throw new CertificateException();
            byte[] digest = hash(chain[0]);
            if (expected == null) {
                observed = digest;
                throw new CertificateException("Check the fingerprint before pairing");
            }
            if (!MessageDigest.isEqual(expected,digest)) throw new CertificateException("Gateway certificate changed");
        }
        SSLContext context() throws GeneralSecurityException {
            SSLContext ctx = SSLContext.getInstance("TLS");
            ctx.init(null,new X509TrustManager[]{this},null);
            return ctx;
        }
    }

    static Gateway probe(String host) throws Exception {
        Endpoint target = new Endpoint(host);
        Leaf validator = new Leaf(null);
        try (Socket wire = new Socket(Proxy.NO_PROXY)) {
            wire.connect(new InetSocketAddress(target.address,target.port), TIMEOUT);
            String local = wire.getLocalAddress().getHostAddress();
            new Endpoint(local);
            try (SSLSocket tls = (SSLSocket) validator.context().getSocketFactory()
                    .createSocket(wire,target.address,target.port,true)) {
                tls.setSoTimeout(TIMEOUT);
                try {
                    tls.startHandshake();
                } catch (SSLException unverified) {
                    if (validator.observed != null) return new Gateway(target,local,validator.observed);
                }
                throw new IOException();
            }
        }
    }

    private JSONObject request(JSONObject fields) throws Exception {
        URL endpoint = new URL("https",address,port,"/cgi-bin/livepanel");
        HttpsURLConnection conn = (HttpsURLConnection) endpoint.openConnection(Proxy.NO_PROXY);
        try {
            conn.setSSLSocketFactory(new Leaf(expected).context().getSocketFactory());
            conn.setHostnameVerifier((name,session) -> {
                if (!address.equals(name)) return false;
                try {
                    return MessageDigest.isEqual(expected,hash((X509Certificate)session.getPeerCertificates()[0]));
                } catch (Exception e) { return false; }
            });
            conn.setUseCaches(false);
            conn.setInstanceFollowRedirects(false);
            conn.setAllowUserInteraction(false);
            conn.setConnectTimeout(TIMEOUT);
            conn.setReadTimeout(TIMEOUT);
            conn.setRequestMethod("POST");
            conn.setDoOutput(true);
            conn.setRequestProperty("Content-Type", "application/json");
            conn.setRequestProperty("Accept", "application/json");
            conn.setRequestProperty("Connection","close");
            byte[] data = fields.toString().getBytes(StandardCharsets.UTF_8);
            conn.setFixedLengthStreamingMode(data.length);
            try (OutputStream out = conn.getOutputStream()) { out.write(data); }
            if (conn.getResponseCode() != 200 || conn.getContentType() == null
                    || !"application/json".equalsIgnoreCase(conn.getContentType().split(";")[0].trim()))
                throw new IOException();
            ByteArrayOutputStream body = new ByteArrayOutputStream();
            try (InputStream in = conn.getInputStream()) {
                byte[] buffer = new byte[2048];
                int n;
                while ((n = in.read(buffer)) != -1) {
                    if (body.size()+n > 65536) throw new IOException();
                    body.write(buffer,0,n);
                }
            }
            JSONObject answer = new JSONObject(body.toString("UTF-8"));
            if (!Boolean.TRUE.equals(answer.opt("ok"))) throw new IOException();
            return answer;
        } finally {
            conn.disconnect();
        }
    }

    void requestDisplay() throws Exception {
        JSONObject reply = request(new JSONObject().put("action", "request"));
        if (!local.equals(reply.getString("ip"))) throw new IOException();
    }

    ViewSession pair(String code) throws Exception {
        if (!code.matches("[0-9]{8}")) throw new IllegalArgumentException();
        JSONObject reply = request(new JSONObject().put("action","pair").put("code",code));
        String token = reply.getString("token");
        if (!token.matches("[-A-Za-z0-9_]{43}")) throw new IOException();
        return new ViewSession(token,reply.getBoolean("demo"));
    }

    final class ViewSession {
        private String token;
        final boolean demo;
        private ViewSession(String token, boolean demo) {
            this.token = token;
            this.demo = demo;
        }

        synchronized JSONObject feed() throws Exception {
            if (token == null) throw new IOException();
            return request(new JSONObject().put("action","feed").put("token",token));
        }
        synchronized void leave() {
            if (token == null) return;
            String previous = token;
            token = null;
            try { request(new JSONObject().put("action","leave").put("token",previous)); }
            catch (Exception ignored) { /* Local authorization is already cleared. */ }
        }
    }
}
