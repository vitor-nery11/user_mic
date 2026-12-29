using System;
using System.Diagnostics;
using System.IO;
using System.Net.Sockets;
using System.Text;
using System.Threading;

namespace CelularMicLauncher
{
    internal static class Program
    {
        private const int DefaultServerPort = 8443;

        private static int ParsePort(string[] args)
        {
            for (int i = 0; i < args.Length; i++)
            {
                string arg = args[i];
                if (string.Equals(arg, "--port", StringComparison.OrdinalIgnoreCase) && i + 1 < args.Length)
                {
                    int parsed;
                    if (int.TryParse(args[i + 1], out parsed) && parsed > 0 && parsed <= 65535)
                    {
                        return parsed;
                    }
                }
                else if (arg.StartsWith("--port=", StringComparison.OrdinalIgnoreCase))
                {
                    int parsed;
                    if (int.TryParse(arg.Substring("--port=".Length), out parsed) && parsed > 0 && parsed <= 65535)
                    {
                        return parsed;
                    }
                }
            }
            return DefaultServerPort;
        }

        private static string QuoteArg(string arg)
        {
            if (string.IsNullOrEmpty(arg))
            {
                return "\"\"";
            }
            if (arg.IndexOfAny(new[] { ' ', '\t', '"' }) == -1)
            {
                return arg;
            }
            var sb = new StringBuilder();
            sb.Append('"');
            int backslashes = 0;
            foreach (char c in arg)
            {
                if (c == '\\')
                {
                    backslashes++;
                }
                else if (c == '"')
                {
                    sb.Append('\\', backslashes * 2 + 1);
                    sb.Append('"');
                    backslashes = 0;
                }
                else
                {
                    if (backslashes > 0)
                    {
                        sb.Append('\\', backslashes);
                        backslashes = 0;
                    }
                    sb.Append(c);
                }
            }
            if (backslashes > 0)
            {
                sb.Append('\\', backslashes * 2);
            }
            sb.Append('"');
            return sb.ToString();
        }

        private static string BuildArguments(string[] args)
        {
            var sb = new StringBuilder("-u -m celular_mic.main");
            foreach (string arg in args)
            {
                sb.Append(' ');
                sb.Append(QuoteArg(arg));
            }
            return sb.ToString();
        }

        private static bool IsPortOpen(int port)
        {
            try
            {
                using (var client = new TcpClient())
                {
                    var result = client.BeginConnect("127.0.0.1", port, null, null);
                    bool connected = result.AsyncWaitHandle.WaitOne(TimeSpan.FromMilliseconds(250));
                    if (!connected)
                    {
                        return false;
                    }
                    client.EndConnect(result);
                    return true;
                }
            }
            catch
            {
                return false;
            }
        }

        private static void OpenDashboard(string dashboardUrl)
        {
            try
            {
                Process.Start(new ProcessStartInfo
                {
                    FileName = dashboardUrl,
                    UseShellExecute = true
                });
            }
            catch (Exception ex)
            {
                Console.WriteLine("Nao foi possivel abrir o navegador automaticamente: " + ex.Message);
                Console.WriteLine("Acesse manualmente: " + dashboardUrl);
            }
        }

        private static int Main(string[] args)
        {
            Console.Title = "Celular Mic";

            int serverPort = ParsePort(args);
            string dashboardUrl = "https://127.0.0.1:" + serverPort + "/pc";

            if (IsPortOpen(serverPort))
            {
                Console.WriteLine("O servidor Celular Mic ja esta rodando na porta " + serverPort + ".");
                Console.WriteLine("Abrindo painel: " + dashboardUrl);
                OpenDashboard(dashboardUrl);
                return 0;
            }

            string rootDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar);
            string backendDir = Path.Combine(rootDir, "backend");
            string pythonExe = Path.Combine(backendDir, ".venv", "Scripts", "python.exe");

            if (!File.Exists(pythonExe))
            {
                Console.WriteLine("Erro: ambiente Python nao encontrado em:");
                Console.WriteLine("  " + pythonExe);
                Console.WriteLine("Execute start.bat uma vez para criar o ambiente virtual.");
                Console.WriteLine("Pressione Enter para sair...");
                Console.ReadLine();
                return 1;
            }

            var startInfo = new ProcessStartInfo
            {
                FileName = pythonExe,
                Arguments = BuildArguments(args),
                WorkingDirectory = backendDir,
                UseShellExecute = false
            };
            startInfo.EnvironmentVariables["PYTHONPATH"] = "src";

            var proc = new Process { StartInfo = startInfo };
            int shutdownStarted = 0;

            Console.CancelKeyPress += (sender, e) =>
            {
                // Mantem o launcher vivo enquanto o Python encerra graciosamente via Ctrl+C.
                e.Cancel = true;
                if (Interlocked.Exchange(ref shutdownStarted, 1) == 0)
                {
                    var killer = new Thread(() =>
                    {
                        try
                        {
                            if (!proc.WaitForExit(5000) && !proc.HasExited)
                            {
                                proc.Kill();
                            }
                        }
                        catch
                        {
                        }
                    })
                    {
                        IsBackground = true
                    };
                    killer.Start();
                }
            };

            try
            {
                proc.Start();
            }
            catch (Exception ex)
            {
                Console.WriteLine("Erro ao iniciar o servidor: " + ex.Message);
                Console.WriteLine("Pressione Enter para sair...");
                Console.ReadLine();
                return 1;
            }

            var opener = new Thread(() =>
            {
                for (int i = 0; i < 40; i++)
                {
                    if (proc.HasExited)
                    {
                        return;
                    }
                    if (IsPortOpen(serverPort))
                    {
                        OpenDashboard(dashboardUrl);
                        return;
                    }
                    Thread.Sleep(250);
                }
            })
            {
                IsBackground = true
            };
            opener.Start();

            proc.WaitForExit();
            if (proc.ExitCode != 0)
            {
                Console.WriteLine();
                Console.WriteLine("O servidor encerrou com codigo " + proc.ExitCode + ". Pressione Enter para sair...");
                Console.ReadLine();
            }
            return proc.ExitCode;
        }
    }
}
