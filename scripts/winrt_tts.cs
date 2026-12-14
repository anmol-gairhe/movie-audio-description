using System;
using System.IO;
using System.Linq;
using System.Threading;
using Windows.Foundation;
using Windows.Media.SpeechSynthesis;
using Windows.Storage.Streams;

class Program {
    static T WaitOp<T>(IAsyncOperation<T> op) {
        var ev = new ManualResetEvent(false);
        op.Completed = (info, status) => ev.Set();
        ev.WaitOne();
        return op.GetResults();
    }

    static int Main(string[] args) {
        Console.OutputEncoding = System.Text.Encoding.UTF8;
        if (args.Length > 0 && args[0] == "--list") {
            foreach (var v in SpeechSynthesizer.AllVoices) {
                Console.WriteLine(v.DisplayName + " | " + v.Language + " | " + v.Gender + " | " + v.Id);
            }
            return 0;
        }
        if (args.Length < 3) {
            Console.Error.WriteLine("Usage: winrt_tts.exe <voice_substr> <out_wav> <text_file> [rate]");
            return 1;
        }
        string voiceSub = args[0];
        string outWav = args[1];
        string textFile = args[2];
        double rate = args.Length >= 4
            ? double.Parse(args[3], System.Globalization.CultureInfo.InvariantCulture)
            : 1.0;
        string text = File.ReadAllText(textFile, System.Text.Encoding.UTF8);

        var synth = new SpeechSynthesizer();
        var voice = SpeechSynthesizer.AllVoices.FirstOrDefault(v =>
            v.DisplayName.IndexOf(voiceSub, StringComparison.OrdinalIgnoreCase) >= 0 ||
            v.Language.IndexOf(voiceSub, StringComparison.OrdinalIgnoreCase) >= 0);
        if (voice != null) {
            synth.Voice = voice;
        }
        synth.Options.SpeakingRate = rate;

        using (var stream = WaitOp(synth.SynthesizeTextToStreamAsync(text)))
        using (var reader = new DataReader(stream.GetInputStreamAt(0))) {
            uint size = (uint)stream.Size;
            var loadOp = reader.LoadAsync(size);
            var ev2 = new ManualResetEvent(false);
            loadOp.Completed = (info, status) => ev2.Set();
            ev2.WaitOne();
            loadOp.GetResults();
            byte[] bytes = new byte[size];
            reader.ReadBytes(bytes);
            File.WriteAllBytes(outWav, bytes);
        }
        Console.WriteLine("OK:" + synth.Voice.DisplayName + ":" + new FileInfo(outWav).Length);
        return 0;
    }
}
